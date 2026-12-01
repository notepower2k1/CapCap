"""Clean generated data and report which projects still exist after failures."""
from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import os
import shutil
import time


@dataclass
class CleanupResult:
    projects_checked: bool = False
    remaining_project_ids: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)


def clean_generated_video_data(workspace, *, process_events=lambda: None):
    root=Path(workspace).resolve()
    result=CleanupResult()
    for name in ("projects","temp"):
        directory=root/name
        if not directory.exists():
            directory.mkdir(parents=True,exist_ok=True)
            if name=="projects":result.projects_checked=True
            continue
        # Never follow a cache/project junction outside the writable workspace.
        if not directory.resolve().is_relative_to(root):
            result.errors.append(f"{directory}: outside workspace")
            continue
        for target in list(directory.iterdir()):
            if target.name==".gitkeep" or (name=="temp" and target.suffix.lower()==".log"):
                continue
            if not target.resolve().is_relative_to(directory.resolve()):
                result.errors.append(f"{target}: outside {name}")
                continue
            for attempt in range(4):
                try:
                    if target.is_dir():
                        shutil.rmtree(target)
                    else:
                        target.unlink(missing_ok=True)
                    break
                except FileNotFoundError:
                    break
                except OSError as exc:
                    if attempt==3:
                        result.errors.append(f"{target}: {exc}")
                    else:
                        process_events()
                        time.sleep(.1*(attempt+1))
        if name=="projects":
            result.remaining_project_ids={path.name for path in directory.iterdir() if path.is_dir()}
            result.projects_checked=True
    return result


def retain_existing_project_entries(entries, service, remaining_project_ids, *, video_field):
    return [entry for entry in entries
            if service._build_project_id(entry.get(video_field,"")) in remaining_project_ids]


def delete_project_video_data(workspace, video_path, *, process_events=lambda: None):
    """Delete one project's generated data, without following stored artifact paths."""
    from services.project_service import ProjectService
    root = Path(workspace).resolve()
    result = CleanupResult()
    if not str(video_path or "").strip():
        result.errors.append("A source video path is required.")
        return result
    project_id = ProjectService(str(root))._build_project_id(str(video_path))
    projects = root / "projects"
    temp = root / "temp"
    for directory in (projects, temp):
        if directory.resolve() != directory:
            result.errors.append(f"{directory}: redirected generated data folder")
            return result
    targets = [projects / project_id, temp / "projects" / project_id, temp / project_id]
    source = Path(video_path).resolve()
    # Imported packages can keep their only source copy inside the project.
    # Do not remove that copy along with generated data.
    if source.exists() and any(source.is_relative_to(path.resolve()) for path in targets):
        result.errors.append("The source video is inside this project's data folder. Move it outside the project before deleting.")
        return result
    digests = {hashlib.md5(value.encode("utf-8")).hexdigest()
               for value in (str(video_path), os.path.abspath(video_path))}
    for digest in digests:
        targets.extend((temp / "launcher_thumbs" / f"{digest}.jpg",
                        temp / f"waveform_{digest[:12]}.wav",
                        temp / "timeline_visuals" / f"{digest[:12]}.json"))
        thumbs = temp / "timeline_thumbnails"
        if thumbs.resolve().is_relative_to(temp.resolve()) and thumbs.is_dir():
            targets.extend(thumbs.glob(f"launcher_{digest[:12]}_*.jpg"))
    for target in targets:
        allowed = projects if target.parent == projects else temp
        if not target.resolve().is_relative_to(allowed.resolve()) or target.resolve() == allowed.resolve():
            result.errors.append(f"{target}: outside generated data")
            continue
        for attempt in range(4):
            try:
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)
                break
            except FileNotFoundError:
                break
            except OSError as exc:
                if attempt == 3:
                    result.errors.append(f"{target}: {exc}")
                else:
                    process_events()
                    time.sleep(.1 * (attempt + 1))
    result.projects_checked = True
    result.remaining_project_ids = {path.name for path in projects.iterdir() if path.is_dir()} if projects.exists() else set()
    return result
