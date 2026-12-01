import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import hashlib

ROOT=Path(__file__).resolve().parents[1]
for directory in (ROOT,ROOT/'app',ROOT/'ui'):
    sys.path.insert(0,str(directory))
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import QSettings,QTimer,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QDialog,QGridLayout,QMessageBox
from services.project_service import ProjectService
from services.processing_queue import ProcessingQueue
from services.video_data_cleanup import clean_generated_video_data,delete_project_video_data
from services.project_work_mode import project_work_mode
from views import launcher
from views.processing_queue import QueuePanel


class VideoDataCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_clean_keeps_log_and_source_and_removes_caches(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);video=root/'source.mp4';video.write_bytes(b'source')
            service=ProjectService(folder);service.ensure_project(str(video))
            log=root/'temp'/'capcap_runtime.log';log.parent.mkdir();log.write_text('session')
            (log.parent/'preview.wav').write_bytes(b'preview')
            with log.open('a'):
                result=clean_generated_video_data(folder)
            self.assertFalse(result.errors)
            self.assertFalse(result.remaining_project_ids)
            self.assertEqual(log.read_text(),'session')
            self.assertEqual(video.read_bytes(),b'source')
            self.assertFalse((log.parent/'preview.wav').exists())

    def launcher(self, folder):
        settings=QSettings(str(Path(folder)/'settings.ini'),QSettings.IniFormat)
        settings.setValue('ui_work_mode','quality')
        with patch('PySide6.QtCore.QSettings',return_value=settings), \
                patch.object(QTimer,'singleShot'), \
                patch.object(launcher.ProjectCard,'_start_async_thumb_extraction'):
            return launcher.LauncherWindow()

    def test_recent_reload_detaches_and_hides_old_cards_immediately(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launcher,'workspace_root',return_value=folder):
            video=Path(folder)/'source.mp4';video.write_bytes(b'source')
            launcher._save_recent_projects(None,[dict(video_path=str(video))])
            window=self.launcher(folder)
            try:
                self.assertEqual(window.grid.count(),1)
                card=window.grid.itemAt(0).widget()
                launcher._save_recent_projects(None,[])
                window._load_recent()
                self.assertEqual(window.grid.count(),0)
                self.assertTrue(card.isHidden())
                self.assertFalse(window.empty_label.isHidden())
            finally:
                window.deleteLater();self.app.processEvents()

    def test_clean_all_updates_real_launcher_without_restarting(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launcher,'workspace_root',return_value=folder):
            video=Path(folder)/'source.mp4';video.write_bytes(b'source')
            ProjectService(folder).ensure_project(str(video))
            launcher._save_recent_projects(None,[dict(video_path=str(video))])
            window=self.launcher(folder)
            try:
                self.assertEqual(window.grid.count(),1)
                with patch.object(QMessageBox,'exec',return_value=QMessageBox.Yes):
                    window._on_clean_video_data()
                self.assertEqual(window.grid.count(),0)
                self.assertFalse(launcher._load_recent_projects())
                self.assertFalse(window.empty_label.isHidden())
                self.assertTrue(video.is_file())
            finally:
                window.deleteLater();self.app.processEvents()

    def test_delete_button_removes_only_selected_project_and_queue_entry(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launcher,'workspace_root',return_value=folder):
            root=Path(folder);service=ProjectService(folder)
            videos=[root/'first.mp4',root/'second.mp4']
            states=[]
            for video in videos:
                video.write_bytes(b'source')
                state=service.ensure_project(str(video));state.set_setting('ui_work_mode','performance')
                service.save_project(state);states.append(state)
            queue=ProcessingQueue(folder);queue.add([str(video) for video in videos])
            launcher._save_recent_projects(None,[dict(video_path=str(video)) for video in videos])
            window=self.launcher(folder)
            try:
                card=window.grid.itemAt(0).widget()
                self.assertFalse(card._open_enabled)
                self.assertTrue(card.delete_btn.isEnabled())
                with patch.object(QMessageBox,'exec',return_value=QMessageBox.Yes),patch.object(window,'accept') as opened:
                    QTest.mouseClick(card.delete_btn,Qt.LeftButton)
                opened.assert_not_called()
                self.assertFalse(Path(states[0].project_root).exists())
                self.assertTrue(Path(states[1].project_root).exists())
                self.assertEqual([row['video_path'] for row in launcher._load_recent_projects()],[str(videos[1])])
                self.assertEqual([row['video'] for row in ProcessingQueue(folder).jobs],[str(videos[1])])
                self.assertEqual(window.grid.count(),1)
                self.assertEqual(window.grid.itemAt(0).widget().video_path,str(videos[1]))
                self.assertEqual([video.read_bytes() for video in videos],[b'source',b'source'])
            finally:
                window.deleteLater();self.app.processEvents()

    def test_cancel_project_delete_preserves_data_and_card(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launcher,'workspace_root',return_value=folder):
            video=Path(folder)/'source.mp4';video.write_bytes(b'source')
            state=ProjectService(folder).ensure_project(str(video))
            launcher._save_recent_projects(None,[dict(video_path=str(video))])
            window=self.launcher(folder)
            try:
                with patch.object(QMessageBox,'exec',return_value=QMessageBox.No):
                    window.grid.itemAt(0).widget().delete_btn.click()
                self.assertTrue(Path(state.project_root).is_dir())
                self.assertEqual(window.grid.count(),1)
                self.assertEqual(len(launcher._load_recent_projects()),1)
            finally:
                window.deleteLater();self.app.processEvents()

    def test_single_project_cleanup_removes_its_caches_and_preserves_other_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);video=root/'source.mp4';video.write_bytes(b'source')
            service=ProjectService(folder);state=service.ensure_project(str(video))
            other=root/'other.mp4';other.write_bytes(b'other');other_state=service.ensure_project(str(other))
            digest=hashlib.md5(str(video).encode()).hexdigest()
            targets=[root/'temp/projects'/state.project_id/'voice.wav',root/'temp'/state.project_id/'old.wav',
                     root/'temp/launcher_thumbs'/f'{digest}.jpg',root/'temp'/f'waveform_{digest[:12]}.wav',
                     root/'temp/timeline_visuals'/f'{digest[:12]}.json',
                     root/'temp/timeline_thumbnails'/f'launcher_{digest[:12]}_v4_000.jpg']
            for target in targets:
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b'cache')
            keep=root/'temp/keep.wav';keep.write_bytes(b'keep')
            result=delete_project_video_data(folder,str(video))
            self.assertFalse(result.errors)
            self.assertFalse(Path(state.project_root).exists())
            self.assertTrue(Path(other_state.project_root).is_dir())
            self.assertTrue(all(not target.exists() for target in targets))
            self.assertEqual(video.read_bytes(),b'source')
            self.assertEqual(keep.read_bytes(),b'keep')

    def test_single_cleanup_refuses_source_inside_selected_data_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'projects/imported/source.mp4'
            source.parent.mkdir(parents=True);source.write_bytes(b'only copy')
            with patch.object(ProjectService,'_build_project_id',return_value='imported'):
                result=delete_project_video_data(folder,str(source))
            self.assertTrue(result.errors)
            self.assertFalse(result.projects_checked)
            self.assertEqual(source.read_bytes(),b'only copy')

    @unittest.skipUnless(os.name=='nt','Windows file sharing lock')
    def test_delete_project_retains_history_on_locked_data_then_removes_card_on_retry(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launcher,'workspace_root',return_value=folder):
            root=Path(folder);video=root/'source.mp4';video.write_bytes(b'source')
            service=ProjectService(folder);state=service.ensure_project(str(video))
            wav=Path(state.project_root)/'audio/locked.wav';wav.write_bytes(b'voice')
            launcher._save_recent_projects(None,[dict(video_path=str(video))])
            window=self.launcher(folder)
            try:
                with patch.object(QMessageBox,'exec',return_value=QMessageBox.Yes):
                    with wav.open('rb'):
                        window._on_delete_project(str(video))
                    self.assertTrue(Path(state.project_root).is_dir())
                    self.assertEqual(window.grid.count(),1)
                    self.assertEqual(len(launcher._load_recent_projects()),1)
                    window._on_delete_project(str(video))
                self.assertFalse(Path(state.project_root).exists())
                self.assertEqual(window.grid.count(),0)
                self.assertFalse(launcher._load_recent_projects())
                self.assertEqual(video.read_bytes(),b'source')
            finally:
                window.deleteLater();self.app.processEvents()

    def test_delete_project_refuses_redirected_project_root(self):
        with tempfile.TemporaryDirectory() as folder,tempfile.TemporaryDirectory() as outside:
            root=Path(folder);video=root/'source.mp4';video.write_bytes(b'source')
            victim=Path(outside)/'keep.txt';victim.write_text('keep')
            try:
                (root/'projects').symlink_to(outside,target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Symlink creation unavailable: {exc}')
            result=delete_project_video_data(folder,str(video))
            self.assertTrue(result.errors)
            self.assertFalse(result.projects_checked)
            self.assertEqual(victim.read_text(),'keep')

    @unittest.skipUnless(os.name=='nt','Windows file sharing lock')
    def test_launcher_retains_locked_project_then_clears_history_and_queue_on_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);video=root/'source.mp4';video.write_bytes(b'source')
            service=ProjectService(folder);state=service.ensure_project(str(video))
            state.set_setting('ui_work_mode','performance');service.save_project(state)
            wav=Path(state.project_root)/'audio'/'locked.wav';wav.write_bytes(b'voice')
            window=QDialog();window.grid=QGridLayout(window)
            window._load_recent=lambda:None
            window._queue_panel=QueuePanel(folder,window)
            panel=window._queue_panel;panel.store.add([str(video)]);panel.refresh()
            with patch.object(launcher,'workspace_root',return_value=folder), \
                 patch.object(QMessageBox,'exec',return_value=QMessageBox.Yes):
                launcher._save_recent_projects(None,[dict(video_path=str(video))])
                with wav.open('rb'):
                    launcher.LauncherWindow._on_clean_video_data(window)
                self.assertTrue(Path(state.project_root).is_dir())
                self.assertEqual(len(launcher._load_recent_projects()),1)
                self.assertEqual(len(ProcessingQueue(folder).jobs),1)
                self.assertEqual(panel.table.rowCount(),1)
                launcher.LauncherWindow._on_clean_video_data(window)
                self.assertFalse(launcher._load_recent_projects())
                self.assertFalse(ProcessingQueue(folder).jobs)
                self.assertEqual(panel.table.rowCount(),0)
                self.assertIsNone(project_work_mode(folder,str(video)))
                self.assertFalse(panel.store.add([str(video)]))
                self.assertEqual(len(panel.store.jobs),1)
                self.assertTrue(video.is_file())
            window.deleteLater()
            self.app.processEvents()


if __name__=='__main__':unittest.main()
