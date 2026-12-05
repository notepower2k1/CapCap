import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / 'app', ROOT / 'ui'):
    sys.path.insert(0, str(path))

from translation.context_updates import ContextRevisions, parse_batch_reply, OPEN, CLOSE
from translation.errors import TranslationValidationError
from services.character_workspace import save_workspace, load_workspace, load_context_revisions
from services.project_service import ProjectService

CUES = [{'start': 0, 'end': 1, 'text': 'I am a senior', 'speaker': 'SPEAKER_00'},
        {'start': 2, 'end': 3, 'text': 'Hello senior', 'speaker': 'SPEAKER_01'}]


def reply(updates, text='1. Translation'):
    return parse_batch_reply(text + '\n' + OPEN + json.dumps(updates) + CLOSE, 1, tracking=True)


def change(**kwargs):
    return dict(kind='profile', field='role', value='Senior', speaker='SPEAKER_00',
                evidence=[{'cue': 1, 'quote': 'I am a senior'}], **kwargs)


def tracker(tmp_path, edited=False):
    save_workspace(str(tmp_path), {'context': 'Campus', 'profiles': {}, 'edited': edited})
    obj = ContextRevisions(CUES, 'Campus', str(tmp_path))
    obj.snapshot(1, 0, [CUES[0]['text']], ['SPEAKER_00'])
    return obj


def test_translation_survives_missing_or_invalid_update_block():
    for suffix in ('', OPEN + '{bad}' + CLOSE):
        rows = parse_batch_reply('1. Good translation\n' + suffix, 1, tracking=True)
        assert rows == ['Good translation']
        assert rows.context_error
        assert rows.context_updates == []
    with pytest.raises(TranslationValidationError):
        parse_batch_reply('1. Missing second\n' + OPEN + '[]' + CLOSE, 2, tracking=True)


def test_new_information_persists_and_marks_old_versions_for_review(tmp_path):
    obj = tracker(tmp_path)
    obj.snapshot(2, 1, [CUES[1]['text']], ['SPEAKER_00'])
    obj.commit(1, reply([change()]))
    assert obj.version == 1
    assert load_workspace(str(tmp_path))['profiles']['SPEAKER_00']['role'] == 'Senior'
    data = load_context_revisions(str(tmp_path), CUES)
    assert data['affected_cues'] == [0, 1]
    assert data['version'] == 1
    record, history = obj.snapshot(3, 2, ['Next'], ['SPEAKER_00'])
    assert record['version'] == 1
    assert history[0]['version'] == 1


@pytest.mark.parametrize('edited', [False, True])
def test_existing_or_manual_rules_are_never_silently_replaced(tmp_path, edited):
    obj = tracker(tmp_path, edited)
    obj.workspace['profiles'] = {'SPEAKER_00': {'role': 'User role'}}
    obj.commit(1, reply([change()]))
    assert obj.version == 0
    assert obj.workspace['profiles']['SPEAKER_00']['role'] == 'User role'
    assert len(obj.review) == 1
    assert ContextRevisions(CUES, 'Campus', str(tmp_path)).review == obj.review


@pytest.mark.parametrize('bad', [
    {'evidence': [{'cue': 1, 'quote': 'Not in source'}]},
    {'speaker': 'SPEAKER_99'}, {'field': 'unknown'}, {'evidence': []},
])
def test_unfounded_updates_are_rejected(tmp_path, bad):
    obj = tracker(tmp_path)
    item = change()
    item.update(bad)
    obj.commit(1, reply([item]))
    assert obj.version == 0
    assert obj.history == []
    assert obj.reports


def test_browser_requests_translation_and_updates_together(tmp_path):
    from translation.providers.browser_bridge_provider import BrowserBridgePolisherProvider
    provider = BrowserBridgePolisherProvider(bridge_server=MagicMock())
    provider.context_revisions = tracker(tmp_path)
    raw = '1. Translation\n' + OPEN + json.dumps([change()]) + CLOSE
    with patch.object(provider, '_execute_prompt_on_browser', return_value=raw) as execute:
        rows, _, _ = provider.polish_batch(source_texts=[CUES[0]['text']], source_speakers=['SPEAKER_00'],
                                           src_lang='en', target_lang='vi', context_guidance='Campus')
    assert rows == ['Translation']
    assert rows.context_updates == [change()]
    assert OPEN in execute.call_args.kwargs['system_msg']
    assert execute.call_count == 1


def test_api_requests_translation_and_updates_together(tmp_path):
    from types import SimpleNamespace
    from translation.providers.gemini_polisher import OpenAICompatiblePolisherProvider
    provider = OpenAICompatiblePolisherProvider(provider_id='openai', display_name='Test',
        env_prefix='CONTEXT_TEST', default_base_url='https://example.invalid/v1')
    provider.context_revisions = tracker(tmp_path)
    raw = '1. Translation\n' + OPEN + '[]' + CLOSE
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=raw))])
    with patch.object(provider, 'is_configured', return_value=True), \
         patch.object(provider, '_get_client'), \
         patch.object(provider, '_create_completion', return_value=response) as execute:
        rows, _, _ = provider.polish_batch(source_texts=[CUES[0]['text']], source_speakers=['SPEAKER_00'],
            src_lang='en', target_lang='vi', context_guidance='Campus', batch_number=1)
    assert rows == ['Translation']
    assert rows.context_updates == []
    assert execute.call_count == 1


def test_partial_retranslation_cannot_overwrite_full_project_context(tmp_path):
    save_workspace(str(tmp_path), {'context': 'Campus', 'profiles': {}})
    (tmp_path / 'analysis' / 'transcript_segments.json').write_text(json.dumps(CUES), encoding='utf-8')
    assert not ContextRevisions(CUES[:1], 'Campus', str(tmp_path)).enabled
    assert ContextRevisions(CUES, 'Campus', str(tmp_path)).enabled


def test_editor_exposes_evidence_and_can_mark_proposals_reviewed(tmp_path):
    import runpy
    from PySide6.QtWidgets import QPushButton, QPlainTextEdit
    from i18n import t
    from services.project_service import ProjectService
    from services.character_workspace import source_signature
    harness = runpy.run_path(str(ROOT / 'tests/test_character_workspace.py'))
    gui, controller, previous = harness['editor_for'](tmp_path)
    previous.reject()
    path = Path(controller.root()) / 'analysis' / 'translation_context.json'
    ProjectService._write_json_atomically(str(path), {
        'source_digest': source_signature(gui.current_segments, '', ''),
        'review': [dict(change(), batch=1, previous='Student')], 'affected_cues': [0], 'version': 2,
    })
    dialog = harness['CharacterEditor'](controller)
    assert 0 in dialog.model.pending
    assert any('Senior' in widget.toPlainText() for widget in dialog.findChildren(QPlainTextEdit))
    button = next(widget for widget in dialog.findChildren(QPushButton) if widget.text() == t('Mark proposals as reviewed'))
    with patch.object(controller, 'save_editor', return_value=True):
        button.click()
    assert json.loads(path.read_text(encoding='utf-8'))['review'] == []
    dialog.reject()
    gui.deleteLater()


def test_parallel_updates_commit_in_video_order_and_submission_is_bounded():
    import threading
    from translation.orchestrator import TranslationOrchestrator
    release = threading.Event()
    updates = ContextRevisions(CUES, 'Campus')
    commits = []
    commit = updates.commit
    def ordered(number, rows):
        commits.append(number)
        commit(number, rows)
    updates.commit = ordered
    class Provider:
        supports_context_updates = True
        context_revisions = updates
        def polish_batch(self, **kw):
            n = kw['batch_number']
            updates.snapshot(n, kw['start_offset'], kw['source_texts'], kw['source_speakers'])
            if n == 1:
                assert release.wait(3)
            return reply([change()] if n == 1 else []), [], 'test'
    TranslationOrchestrator()._run_ai_batch_requests(
        polisher=Provider(), batches=[([c['text']], None, 1000, [c['speaker']]) for c in CUES],
        src_lang='en', target_lang='vi', style_instruction='', max_workers=2,
        base_segments=CUES, batch_callback=lambda start, _: release.set() if start == 1 else None,
    )
    assert commits == [1, 2]
    assert updates.version == 1


def test_parallel_failure_preserves_context_from_later_successful_batch(tmp_path):
    import threading
    from translation.orchestrator import TranslationOrchestrator

    release_failure = threading.Event()
    cues = CUES + [dict(start=4, end=5, text='At the university', speaker='SPEAKER_00')]
    updates = ContextRevisions(cues, 'Campus', str(tmp_path))
    commits = []
    commit = updates.commit

    def ordered(number, rows):
        commits.append(number)
        commit(number, rows)

    updates.commit = ordered

    class Provider:
        supports_context_updates = True
        context_revisions = updates

        def polish_batch(self, **kw):
            n = kw['batch_number']
            updates.snapshot(n, kw['start_offset'], kw['source_texts'], kw['source_speakers'])
            if n == 2:
                assert release_failure.wait(3)
                raise TranslationValidationError('Invalid second batch')
            changes = [dict(kind='context', field='context', value='University setting',
                            evidence=[{'cue': 1, 'quote': 'At the university'}])] if n == 3 else []
            return reply(changes), [], 'test'

    with pytest.raises(TranslationValidationError, match='Invalid second batch'):
        TranslationOrchestrator()._run_ai_batch_requests(
            polisher=Provider(), batches=[([cue['text']], None, 1000, [cue['speaker']]) for cue in cues],
            src_lang='en', target_lang='vi', style_instruction='', max_workers=2,
            base_segments=cues, batch_callback=lambda start, _: release_failure.set() if start == 2 else None,
        )
    assert commits == [1, 3]
    assert load_workspace(str(tmp_path))['context'] == 'University setting'
    assert ProjectService.load_dialogue_context(str(tmp_path)) == 'University setting'
