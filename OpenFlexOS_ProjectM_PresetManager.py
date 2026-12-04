#!/usr/bin/env python3
import os, json, re, shutil, subprocess, tempfile
from pathlib import Path
import sys
import importlib


def missing_dependencies():
    missing = []
    try:
        for module in ('PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtWidgets'):
            importlib.import_module(module)
    except (ImportError, OSError):
        missing.append('python-pyqt6')
    if (not shutil.which('projectM-pulseaudio')
            or not Path('/usr/share/projectM/config.inp').is_file()
            or not any(p.is_file() and p.suffix.lower() in ('.milk', '.prjm', '.so')
                       for p in Path('/usr/share/projectM/presets').rglob('*'))):
        missing.append('projectm-pulseaudio')
    for command, package in [('pactl', 'libpulse'), ('xdotool', 'xdotool')]:
        if not shutil.which(command):
            missing.append(package)
    return missing


def check_dependencies():
    missing = missing_dependencies()
    if not missing:
        return
    command = ['sudo', 'pacman', '-S', '--needed', *missing]
    print('OpenFlexOS ProjectM Preset Manager\n\nMissing required packages:', flush=True)
    for package in missing:
        print('  - ' + package)
    print('\nInstall the missing packages using:\n\n' + ' '.join(command), flush=True)
    if not sys.stdin.isatty():
        print('Please run the application from a terminal to install dependencies.')
        sys.exit(1)
    try:
        answer = input('\nWould you like to install them now? [y/N]: ').strip().lower()
        if answer not in ('y', 'yes'):
            sys.exit(1)
        subprocess.run(command, check=True)
    except (EOFError, KeyboardInterrupt, OSError, subprocess.CalledProcessError) as exc:
        print('Installation cancelled or failed:', exc, file=sys.stderr)
        sys.exit(1)
    # Start a fresh interpreter so newly installed Python modules are visible.
    os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], '--dependencies-installed'])


if __name__ == '__main__':
    if '--dependencies-installed' in sys.argv:
        sys.argv.remove('--dependencies-installed')
        remaining = missing_dependencies()
        if remaining:
            print('Dependencies still unavailable: ' + ', '.join(remaining), file=sys.stderr)
            print('Check your ProjectM preset files and Python environment.', file=sys.stderr)
            sys.exit(1)
    else:
        check_dependencies()

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QLabel, QLineEdit, QListWidget, QComboBox, QPushButton, QMessageBox, QCheckBox, QInputDialog, QFileDialog)
import xml.etree.ElementTree as ET
ROOT=Path('/usr/share/projectM/presets')
BASE=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'OpenFlexOS'/'Visualizer'/'playlists'
CONFIG=Path('/usr/share/projectM/config.inp')
PREFERENCES=BASE.parent/'preset-manager.json'
class Manager(QMainWindow):
    def __init__(self):
        super().__init__()
        self.proc=None; self.temp=None; self.source=None; self.preview_job=None
        BASE.mkdir(parents=True,exist_ok=True)
        self.all=sorted((p for p in ROOT.rglob('*') if p.is_file() and p.suffix.lower() in ('.milk','.prjm','.so')),key=lambda p:str(p).lower())
        self.filtered=[]
        self.setWindowTitle('OpenFlexOS ProjectM Preset Manager'); self.resize(1100,650)
        self.show_audio_hint=QAction('Show audio preview reminder',self,checkable=True)
        self.show_audio_hint.setChecked(True)
        try: self.show_audio_hint.setChecked(json.loads(PREFERENCES.read_text()).get('show_audio_hint',True) is not False)
        except (OSError,ValueError,AttributeError): pass
        self.show_audio_hint.toggled.connect(self.save_preferences)
        self.menuBar().addMenu('Settings').addAction(self.show_audio_hint)
        central=QWidget(); self.setCentralWidget(central); layout=QVBoxLayout(central)
        self.search=QLineEdit(); self.search.setPlaceholderText('Search installed presets…'); self.search.setClearButtonEnabled(True); layout.addWidget(self.search)
        split=QSplitter(Qt.Orientation.Horizontal); layout.addWidget(split,1)
        left=QWidget(); right=QWidget(); split.addWidget(left); split.addWidget(right); split.setSizes([650,450])
        l=QVBoxLayout(left); r=QVBoxLayout(right)
        self.count=QLabel('Installed presets'); l.addWidget(self.count)
        self.list=QListWidget(); l.addWidget(self.list,1)
        r.addWidget(QLabel('Your playlist')); self.combo=QComboBox(); r.addWidget(self.combo)
        self.saved=QListWidget(); r.addWidget(self.saved,1)
        self.buttons(l,[('Previous','media-skip-backward',lambda:self.step(-1)),('Preview','media-playback-start',self.preview),('Next','media-skip-forward',lambda:self.step(1)),('Stop','media-playback-stop',self.stop)])
        self.buttons(l,[('Add to playlist','list-add',self.add)])
        self.buttons(r,[('New','document-new',self.new),('Rename','document-edit',self.rename),('Remove','list-remove',self.remove)])
        self.buttons(r,[('Copy preset path','edit-copy',self.copy),('Save playlist','document-save',self.save_playlist)])
        self.refresh_names('Favourites'); self.load(); self.filter()
        self.combo.currentTextChanged.connect(self.load); self.search.textChanged.connect(self.filter); self.list.itemDoubleClicked.connect(lambda _:self.preview())
        self.timer=QTimer(self); self.timer.timeout.connect(self.route); self.timer.start(1000)
    def buttons(self,layout,items):
        row=QHBoxLayout(); layout.addLayout(row)
        for label,icon,fn in items:
            button=QPushButton(QIcon.fromTheme(icon),label); button.clicked.connect(fn); row.addWidget(button)
    def status(self,text): self.statusBar().showMessage(text)
    def schedule(self,fn):
        self.preview_job=QTimer(self); self.preview_job.setSingleShot(True); self.preview_job.timeout.connect(fn); self.preview_job.start(100)
    def error(self,title,text): QMessageBox.critical(self,title,text)
    def save_preferences(self):
        try:
            with tempfile.NamedTemporaryFile('w',dir=PREFERENCES.parent,delete=False) as f:
                temporary=Path(f.name)
                json.dump({'show_audio_hint':self.show_audio_hint.isChecked()},f,indent=4)
            try: os.replace(temporary,PREFERENCES)
            finally: temporary.unlink(missing_ok=True)
        except OSError as e:
            self.error('Settings could not be saved',str(e))
    def audio_hint(self):
        if not self.show_audio_hint.isChecked(): return
        dialog=QMessageBox(self); dialog.setWindowTitle('Audio visualisation preview'); dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setText('Please play some music or audio to experience the full effect of this visualisation.')
        dialog.setInformativeText('Some effects may appear dark or inactive when no audio is playing.')
        hide=QCheckBox("Don't show this message again"); dialog.setCheckBox(hide); dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
        if dialog.exec()==QMessageBox.StandardButton.Ok and hide.isChecked(): self.show_audio_hint.setChecked(False)
    def folder(self): return BASE/self.combo.currentText()
    def refresh_names(self,name):
        (BASE/name).mkdir(exist_ok=True); self.combo.blockSignals(True); self.combo.clear(); self.combo.addItems(sorted(p.name for p in BASE.iterdir() if p.is_dir())); self.combo.setCurrentText(name); self.combo.blockSignals(False)
    def load(self):
        self.saved.clear(); self.entries=sorted(p for p in self.folder().iterdir() if p.is_symlink()); self.saved.addItems([p.name for p in self.entries])
    def filter(self):
        self.filtered=[p for p in self.all if self.search.text().lower() in str(p.relative_to(ROOT)).lower()]; self.list.clear(); self.list.addItems([str(p.relative_to(ROOT)) for p in self.filtered]); self.count.setText(f'Installed presets — {len(self.filtered)} of {len(self.all)}'); self.list.setCurrentRow(0)
    def selected(self):
        i=self.list.currentRow(); return self.filtered[i] if 0<=i<len(self.filtered) else None
    def step(self,n):
        i=self.list.currentRow()+n
        if 0<=i<len(self.filtered): self.list.setCurrentRow(i); self.preview()
    def stop(self):
        if self.preview_job is not None:
            self.preview_job.stop(); self.preview_job.deleteLater(); self.preview_job=None
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try: self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired: self.proc.kill(); self.proc.wait()
        self.proc=None
        if self.temp: self.temp.cleanup(); self.temp=None
    def preview(self):
        p=self.selected()
        if not p:return
        self.stop()
        if not shutil.which("xdotool"):
            self.error("Missing dependency", "Install xdotool: sudo pacman -S xdotool")
            return
        try:
            self.temp=tempfile.TemporaryDirectory(prefix='openflexos-preview-'); home=Path(self.temp.name); conf=home/'.projectM'; conf.mkdir(); presets=home/'presets'; presets.mkdir(); (presets/p.name).symlink_to(p)
            base=CONFIG.read_text()
            for k,v in {'Preset Path':presets,'Fullscreen':'false','Window Width':640,'Window Height':480,'Preset Duration':86400,'Smooth Transition Duration':0}.items():
                base,n=re.subn(r'(?m)^\s*'+re.escape(k)+r'\s*=.*$',lambda _:f'{k} = {v}',base)
                if not n:base+=f'\n{k} = {v}\n'
            (conf/'config.inp').write_text(base); env=os.environ.copy(); env['HOME']=str(home); env['XAUTHORITY']=os.environ.get('XAUTHORITY') or str(Path.home()/'.Xauthority'); self.source=subprocess.check_output(['pactl','get-default-sink'],text=True).strip()+'.monitor'; env['PULSE_SOURCE']=self.source
            cookie=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'pulse'/'cookie'
            if cookie.is_file():env.setdefault('PULSE_COOKIE',str(cookie))
            self.proc=subprocess.Popen(['projectM-pulseaudio'],env=env); self.status('Starting preview: '+p.name)
            self.schedule(lambda proc=self.proc: self.activate_preset(proc,p,0))
        except (OSError,subprocess.SubprocessError) as e:self.stop(); self.error('Preview failed',str(e))
    def activate_preset(self,proc,p,attempt):
        if self.preview_job: self.preview_job.deleteLater()
        self.preview_job=None
        if proc is not self.proc or proc.poll() is not None:
            return
        try:
            result=subprocess.run(['xdotool','search','--onlyvisible','--pid',str(proc.pid)],capture_output=True,text=True,timeout=2)
            windows=result.stdout.split()
            for window in windows:
                owner=subprocess.run(['xdotool','getwindowpid',window],capture_output=True,text=True,timeout=2)
                if owner.returncode != 0 or owner.stdout.strip()!=str(proc.pid):
                    continue
                subprocess.run(['xdotool','key','--window',window,'n'],check=True,capture_output=True,timeout=2)
                self.status('Preview: '+p.name)
                self.audio_hint()
                return
        except (OSError,subprocess.SubprocessError):
            pass
        if attempt < 99:
            self.schedule(lambda: self.activate_preset(proc,p,attempt+1))
        else:
            self.status('Automatic preset activation failed. Click the preview window and press N.')
            if proc is self.proc and proc.poll() is None:
                self.audio_hint()
    def route(self):
        if self.proc and self.proc.poll() is None:
            try:
                for s in json.loads(subprocess.check_output(['pactl','-f','json','list','source-outputs'],text=True)):
                    if str(s.get('properties',{}).get('application.process.id'))==str(self.proc.pid):
                        subprocess.run(['pactl','move-source-output',str(s['index']),self.source],capture_output=True)
            except (OSError,ValueError,subprocess.SubprocessError):pass
    def add(self):
        p=self.selected()
        if not p:return
        if any(x.resolve()==p.resolve() for x in self.entries):return
        dest=self.folder()/p.name; i=2
        while dest.exists() or dest.is_symlink():dest=self.folder()/f'{p.stem} ({i}){p.suffix}'; i+=1
        dest.symlink_to(p); self.load(); self.status('Added: '+p.name)
    def remove(self):
        i=self.saved.currentRow()
        if i>=0:self.entries[i].unlink(); self.load()
    def ask_name(self):
        n,ok=QInputDialog.getText(self,'Playlist','Playlist name:')
        n=n.strip()
        if not ok or not n:return None
        if n in ('.','..') or '/' in n or (BASE/n).exists():self.error('Invalid name','Choose a unique folder name.'); return None
        return n
    def new(self):
        n=self.ask_name()
        if n:self.refresh_names(n); self.load()
    def rename(self):
        n=self.ask_name()
        if n:self.folder().rename(BASE/n); self.refresh_names(n); self.load()
    def copy(self):
        QApplication.clipboard().setText(str(self.folder())); self.status('Copied playlist directory: '+str(self.folder()))
    def save_playlist(self):
        if not self.entries:
            QMessageBox.information(self,'Save playlist','Add at least one preset first.')
            return
        filename,_=QFileDialog.getSaveFileName(self,'Save projectM playlist',str(Path.home()/self.combo.currentText()),'All files (*)')
        if not filename:return
        try:
            destination=Path(filename)
            if destination.is_symlink() or destination.resolve().is_relative_to(ROOT.resolve()) or destination.resolve().is_relative_to(BASE.resolve()):
                raise ValueError('Choose a file outside the installed presets and internal playlist directories.')
            playlist=ET.Element('presetplaylist')
            ET.SubElement(playlist,'description')
            for entry in self.entries:
                target=entry.resolve(strict=True)
                item=ET.SubElement(playlist,'item')
                ET.SubElement(item,'name').text=entry.name
                ET.SubElement(item,'url').text=str(target)
                ET.SubElement(item,'rating').text='3'
                ET.SubElement(item,'breedability').text='3'
            ET.ElementTree(playlist).write(destination,encoding='UTF-8',xml_declaration=True)
            self.status('Saved playlist: '+filename)
        except (OSError,ValueError,RuntimeError) as e:
            self.error('Save playlist failed',str(e))
    def closeEvent(self,event): self.timer.stop(); self.stop(); event.accept()
if __name__=='__main__':
    app=QApplication([]); window=Manager(); window.show(); app.exec()
