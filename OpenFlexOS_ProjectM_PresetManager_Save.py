#!/usr/bin/env python3
import os, json, re, shutil, subprocess, tempfile
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
import xml.etree.ElementTree as ET
ROOT=Path('/usr/share/projectM/presets')
BASE=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'OpenFlexOS'/'Visualizer'/'playlists'
CONFIG=Path('/usr/share/projectM/config.inp')
class Manager:
    def __init__(self, root):
        self.root=root; self.proc=None; self.temp=None; self.source=None; self.preview_job=None
        BASE.mkdir(parents=True,exist_ok=True)
        self.all=sorted((p for p in ROOT.rglob('*') if p.is_file() and p.suffix.lower() in ('.milk','.prjm','.so')),key=lambda p:str(p).lower())
        self.filtered=[]; self.name=tk.StringVar(value='Favourites'); self.search=tk.StringVar(); self.status=tk.StringVar()
        root.title('OpenFlexOS ProjectM Preset Manager'); root.geometry('1000x650')
        top=ttk.Frame(root,padding=8); top.pack(fill='x'); ttk.Label(top,text='Search presets:').pack(side='left'); ttk.Entry(top,textvariable=self.search).pack(side='left',fill='x',expand=True)
        pane=ttk.Panedwindow(root,orient='horizontal'); pane.pack(fill='both',expand=True,padx=8)
        left=ttk.Frame(pane); right=ttk.Frame(pane); pane.add(left,weight=3); pane.add(right,weight=2)
        ttk.Label(left,text='Installed presets').pack(anchor='w'); self.list=self.make_list(left)
        self.combo=ttk.Combobox(right,textvariable=self.name,state='readonly'); self.combo.pack(fill='x'); self.combo.bind('<<ComboboxSelected>>',lambda e:self.load())
        self.saved=self.make_list(right)
        bar=ttk.Frame(left); bar.pack(fill='x');
        for label,fn in [('Previous',lambda:self.step(-1)),('Preview',self.preview),('Next',lambda:self.step(1)),('Stop',self.stop),('Add to playlist',self.add)]: ttk.Button(bar,text=label,command=fn).pack(side='left')
        bar=ttk.Frame(right); bar.pack(fill='x')
        for label,fn in [('New',self.new),('Rename',self.rename),('Remove',self.remove),('Copy preset path',self.copy)]: ttk.Button(bar,text=label,command=fn).pack(side='left')
        ttk.Button(right,text='Save playlist',command=self.save_playlist).pack(fill='x',pady=(4,0))
        ttk.Label(root,textvariable=self.status,padding=8).pack(fill='x'); self.search.trace_add('write',lambda *_:self.filter()); self.list.bind('<Double-1>',lambda e:self.preview()); root.protocol('WM_DELETE_WINDOW',self.close)
        self.refresh_names(); self.load(); self.filter(); root.after(500,self.route)
    def make_list(self,parent):
        frame=ttk.Frame(parent); frame.pack(fill='both',expand=True); box=tk.Listbox(frame,exportselection=False); scroll=ttk.Scrollbar(frame,command=box.yview); box.configure(yscrollcommand=scroll.set); scroll.pack(side='right',fill='y'); box.pack(side='left',fill='both',expand=True); return box
    def folder(self): return BASE/self.name.get()
    def refresh_names(self):
        self.folder().mkdir(exist_ok=True); self.combo['values']=sorted(p.name for p in BASE.iterdir() if p.is_dir())
    def load(self):
        self.saved.delete(0,'end'); self.entries=sorted(p for p in self.folder().iterdir() if p.is_symlink());
        for p in self.entries: self.saved.insert('end',p.name)
    def filter(self):
        self.filtered=[p for p in self.all if self.search.get().lower() in str(p.relative_to(ROOT)).lower()]; self.list.delete(0,'end');
        for p in self.filtered: self.list.insert('end',str(p.relative_to(ROOT)))
        self.status.set(f'{len(self.filtered)} of {len(self.all)} presets');
        if self.filtered: self.list.selection_set(0)
    def selected(self):
        s=self.list.curselection(); return self.filtered[s[0]] if s else None
    def step(self,n):
        s=self.list.curselection(); i=(s[0] if s else 0)+n
        if 0<=i<len(self.filtered): self.list.selection_clear(0,'end'); self.list.selection_set(i); self.list.see(i); self.preview()
    def stop(self):
        if self.preview_job is not None:
            self.root.after_cancel(self.preview_job); self.preview_job=None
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
            messagebox.showerror("Missing dependency", "Install xdotool: sudo pacman -S xdotool")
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
            self.proc=subprocess.Popen(['projectM-pulseaudio'],env=env); self.status.set('Starting preview: '+p.name)
            self.preview_job=self.root.after(100,lambda proc=self.proc: self.activate_preset(proc,p,0))
        except (OSError,subprocess.SubprocessError) as e:self.stop(); messagebox.showerror('Preview failed',str(e))
    def activate_preset(self,proc,p,attempt):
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
                self.status.set('Preview: '+p.name)
                return
        except (OSError,subprocess.SubprocessError):
            pass
        if attempt < 99:
            self.preview_job=self.root.after(100,lambda: self.activate_preset(proc,p,attempt+1))
        else:
            self.status.set('Automatic preset activation failed. Click the preview window and press N.')
    def route(self):
        if self.proc and self.proc.poll() is None:
            try:
                for s in json.loads(subprocess.check_output(['pactl','-f','json','list','source-outputs'],text=True)):
                    if str(s.get('properties',{}).get('application.process.id'))==str(self.proc.pid):
                        subprocess.run(['pactl','move-source-output',str(s['index']),self.source],capture_output=True)
            except (OSError,ValueError,subprocess.SubprocessError):pass
        self.root.after(1000,self.route)
    def add(self):
        p=self.selected()
        if not p:return
        if any(x.resolve()==p.resolve() for x in self.entries):return
        dest=self.folder()/p.name; i=2
        while dest.exists() or dest.is_symlink():dest=self.folder()/f'{p.stem} ({i}){p.suffix}'; i+=1
        dest.symlink_to(p); self.load(); self.status.set('Added: '+p.name)
    def remove(self):
        s=self.saved.curselection()
        if s:self.entries[s[0]].unlink(); self.load()
    def ask_name(self):
        n=simpledialog.askstring('Playlist','Playlist name:')
        if not n:return None
        if n in ('.','..') or '/' in n or (BASE/n).exists():messagebox.showerror('Invalid name','Choose a unique folder name.'); return None
        return n
    def new(self):
        n=self.ask_name()
        if n:self.name.set(n); self.refresh_names(); self.load()
    def rename(self):
        n=self.ask_name()
        if n:self.folder().rename(BASE/n); self.name.set(n); self.refresh_names(); self.load()
    def copy(self):
        self.root.clipboard_clear(); self.root.clipboard_append(str(self.folder())); self.status.set('Copied playlist directory: '+str(self.folder()))
    def save_playlist(self):
        if not self.entries:
            messagebox.showinfo('Save playlist','Add at least one preset first.',parent=self.root)
            return
        filename=filedialog.asksaveasfilename(parent=self.root,title='Save projectM playlist',initialdir=str(Path.home()),initialfile=self.name.get(),filetypes=[('All files','*')],confirmoverwrite=True)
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
            self.status.set('Saved playlist: '+filename)
        except (OSError,ValueError,RuntimeError) as e:
            messagebox.showerror('Save playlist failed',str(e),parent=self.root)
    def close(self):self.stop(); self.root.destroy()
if __name__=='__main__':
    root=tk.Tk(); Manager(root); root.mainloop()
