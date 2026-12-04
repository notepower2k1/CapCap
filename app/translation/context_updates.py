"""Evidence-checked, ordered context revisions accompanying subtitle batches."""
from copy import deepcopy
import json
from pathlib import Path
import re
import threading

from .errors import TranslationValidationError
from .srt_utils import parse_numbered_line_items, validate_texts

OPEN, CLOSE = 'CAPCAP_CONTEXT_UPDATES_JSON:', 'CAPCAP_CONTEXT_UPDATES_END'
INSTRUCTIONS = '''After the numbered translations, append CAPCAP_CONTEXT_UPDATES_JSON: followed by a JSON array,
then CAPCAP_CONTEXT_UPDATES_END on a separate line. Use these literal text markers, not HTML tags.
Use [] if no new evidence changes the character/context information. Do not repeat known facts.
Return at most 8 changes. Each change has kind (profile, relation, context), field, value (max 600 characters),
speaker (provided speaker ID, required for profile/relation), other (provided speaker ID, required for relation),
and evidence: [{"cue":1,"quote":"exact original-language substring from that input cue"}].
Allowed profile fields: name, gender, role, description; relation fields: self, address, relationship;
context field: context. Never infer a relationship from translated wording alone.
The update block is the ONLY exception to the numbered-output-only requirement. Do not put it inside a numbered line.'''


class BatchLines(list):
    pass


def parse_batch_reply(text, count, *, tracking=False, allow_plain=False):
    body, sep, suffix = text.partition(OPEN)
    updates, error = [], ''
    if tracking:
        try:
            if not sep or CLOSE not in suffix:
                raise ValueError('missing context update block')
            raw = suffix.split(CLOSE, 1)[0].strip()
            raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw)
            updates = json.loads(raw)
            if not isinstance(updates, list) or len(updates) > 8:
                raise ValueError('invalid context update array')
        except (ValueError, TypeError) as exc:
            error = str(exc)
            updates = []
    elif not sep:
        body = text
    items = parse_numbered_line_items(body)
    if not items and allow_plain:
        plain = [line.strip() for line in body.splitlines() if line.strip()]
        if len(plain) == count:
            items = list(enumerate(plain, 1))
    if [n for n, _ in items] != list(range(1, count + 1)) or not validate_texts([s for _, s in items], count):
        raise TranslationValidationError(f'Incomplete numbered translation: expected 1..{count}, got {[n for n, _ in items]}')
    result = BatchLines(s for _, s in items)
    result.context_updates, result.context_error = updates, error
    return result


class ContextRevisions:
    def __init__(self, cues, base, project_root='', callback=None):
        from services.character_workspace import load_workspace, source_signature
        self.lock = threading.RLock()
        self.cues, self.base, self.callback = cues or [], base, callback
        self.path = Path(project_root) / 'analysis' / 'translation_context.json' if project_root else None
        self.workspace = load_workspace(project_root) if project_root else {'profiles': {}, 'context': base}
        self.root = project_root
        self.digest = source_signature(self.cues, '', '')
        self.version = int(self.workspace.get('context_version', 0))
        self.history, self.review, self.sent, self.affected = [], [], {}, set()
        self.reports = []
        self.enabled = True
        if project_root:
            try:
                original = json.loads((Path(project_root) / 'analysis' / 'transcript_segments.json').read_text(encoding='utf-8'))
                self.enabled = len(original) == len(self.cues)
            except (OSError, ValueError, TypeError):
                pass
        if self.path and self.path.is_file():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                if (saved.get('source_digest') == self.digest
                        and saved.get('workspace_signature', '') == self.workspace.get('source_signature', '')):
                    self.review = saved.get('review', [])
                    self.affected = set(saved.get('affected_cues', []))
                    if (saved.get('base_context') == self.base and not self.workspace.get('edited')
                            and saved.get('version') == self.version):
                        history = saved.get('history', [])
                        if isinstance(history, list) and all(
                            isinstance(item, dict) and type(item.get('version')) is int
                            and 0 < item['version'] <= self.version and isinstance(item.get('text'), str)
                            for item in history
                        ):
                            self.history = history
            except (OSError, ValueError, TypeError):
                pass
        self.known = {str(c.get('speaker') or c.get('metadata', {}).get('speaker') or '') for c in self.cues} - {''}

    def snapshot(self, number, offset, texts, speakers):
        with self.lock:
            record = {'version': self.version, 'offset': offset, 'texts': list(texts),
                      'speakers': list(speakers or [''] * len(texts))}
            self.sent[number] = record
            return deepcopy(record), deepcopy(self.history)

    def commit(self, number, lines):
        try:
            self._commit(number, lines)
        except OSError as exc:
            print(f'[Context Updates] Persistence failed batch={number}: {exc}', flush=True)

    def _commit(self, number, lines):
        from services.character_workspace import guidance, save_workspace
        from services.project_service import ProjectService
        with self.lock:
            record = self.sent.get(number)
            if record is None:
                return
            if record['version'] == self.version:
                self.affected.difference_update(range(record['offset'], record['offset'] + len(record['texts'])))
            accepted = []
            for item in getattr(lines, 'context_updates', []):
                try:
                    clean = self._validate(item, record)
                except (ValueError, TypeError, KeyError, AttributeError) as exc:
                    self.reports.append({'batch': number, 'error': str(exc)})
                    continue
                kind, field, value = clean['kind'], clean['field'], clean['value']
                profile = self.workspace.setdefault('profiles', {}).setdefault(clean.get('speaker', ''), {}) if kind != 'context' else None
                dest = (self.workspace if kind == 'context' else profile if kind == 'profile'
                        else profile.setdefault('relations', {}).setdefault(clean['other'], {}))
                old = str(dest.get(field) or '').strip()
                if old == value or (kind == 'context' and value in old):
                    continue
                if self.workspace.get('edited') or (kind != 'context' and old and old != clean.get('speaker')):
                    proposal = dict(clean, batch=number, previous=old)
                    if proposal not in self.review:
                        self.review.append(proposal)
                    continue
                dest[field] = (old + '\n' + value).strip() if kind == 'context' else value
                accepted.append(clean)
            if accepted:
                self.version += 1
                text = '\n'.join(json.dumps(item, ensure_ascii=False) for item in accepted)
                self.history.append({'version': self.version, 'text': text})
                touched = {item.get(key) for item in accepted for key in ('speaker', 'other')} - {None, ''}
                if any(item['kind'] == 'context' for item in accepted):
                    touched = set()
                for batch, sent in self.sent.items():
                    if sent['version'] < self.version:
                        self.affected.update(sent['offset'] + i for i, speaker in enumerate(sent['speakers'])
                                             if not touched or speaker in touched)
                self.workspace['context_version'] = self.version
                if self.root:
                    save_workspace(self.root, self.workspace)
                if self.callback:
                    try:
                        self.callback(guidance(self.workspace))
                    except Exception as exc:
                        print(f'[Context Updates] Callback failed: {exc}', flush=True)
            error = getattr(lines, 'context_error', '')
            if error:
                self.reports.append({'batch': number, 'error': error})
            if self.path:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    ProjectService._write_json_atomically(str(self.path), {
                        'source_digest': self.digest, 'version': self.version, 'history': self.history,
                        'base_context': self.base,
                        'workspace_signature': self.workspace.get('source_signature', ''),
                        'review': self.review, 'affected_cues': sorted(self.affected), 'reports': self.reports,
                    })
                except OSError as exc:
                    print(f'[Context Updates] Save failed batch={number}: {exc}', flush=True)
            print(f'[Context Updates] batch={number} used_version={record["version"]} version={self.version} '
                  f'accepted={len(accepted)} review={len(self.review)} affected={len(self.affected)} error={error!r}', flush=True)

    def _validate(self, item, record):
        if not isinstance(item, dict):
            raise ValueError('update is not an object')
        kind, field = item.get('kind'), item.get('field')
        allowed = {'profile': {'name', 'gender', 'role', 'description'},
                   'relation': {'self', 'address', 'relationship'}, 'context': {'context'}}
        if kind not in allowed or field not in allowed[kind]:
            raise ValueError('unknown update field')
        value = item.get('value')
        if not isinstance(value, str) or not value.strip() or len(value) > 600:
            raise ValueError('invalid update value')
        speaker, other = item.get('speaker', ''), item.get('other', '')
        if kind != 'context' and speaker not in self.known:
            raise ValueError('unknown speaker')
        if kind == 'relation' and (other not in self.known or other == speaker):
            raise ValueError('unknown relation target')
        evidence = item.get('evidence')
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 4:
            raise ValueError('missing source evidence')
        for proof in evidence:
            index, quote = proof.get('cue'), proof.get('quote')
            if type(index) is not int or not 1 <= index <= len(record['texts']):
                raise ValueError('invalid evidence cue')
            if not isinstance(quote, str) or not quote.strip() or quote not in record['texts'][index - 1]:
                raise ValueError('evidence quote does not match source')
        return dict(kind=kind, field=field, value=value.strip(), speaker=speaker, other=other, evidence=evidence)
