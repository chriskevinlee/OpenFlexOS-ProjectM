#!/usr/bin/env python3
import argparse
import importlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from array import array

CONFIG = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config') / 'OpenFlexOS' / 'Visualizer' / 'config.json'
DEFAULTS = {
    'audio_source': 'auto', 'silence_detection': True,
    'silence_threshold': -50, 'silence_delay': 2.0,
    'resume_delay': 0.0, 'silence_behaviour': 'black',
    'fullscreen': False, 'fps': 60, 'window_width': 512,
    'window_height': 512, 'preset_duration': 30,
    'transition_duration': 5, 'preset_directory': 'auto'
}

def save_config(values):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=CONFIG.parent, delete=False) as f:
        json.dump(values, f, indent=4); f.write('\n')
    os.replace(f.name, CONFIG)

def load_config():
    if not CONFIG.exists(): save_config(DEFAULTS)
    values = json.loads(CONFIG.read_text())
    if not isinstance(values, dict): raise ValueError('Configuration must be a JSON object')
    unknown = values.keys() - DEFAULTS.keys()
    if unknown: raise ValueError('Unknown settings: ' + ', '.join(sorted(unknown)))
    return DEFAULTS | values

def validate(c):
    for k in ('fullscreen', 'silence_detection'):
        if type(c[k]) is not bool: raise ValueError(k + ' must be true or false')
    for k, lo, hi in [('silence_threshold',-100,0),('silence_delay',0,60),('resume_delay',0,60),('fps',1,240),('window_width',64,16384),('window_height',64,16384),('preset_duration',1,86400),('transition_duration',0,600)]:
        v=c[k]
        if type(v) not in (int,float) or not math.isfinite(v) or not lo <= v <= hi: raise ValueError(f'{k} must be between {lo} and {hi}')
        if k in ('fps','window_width','window_height','preset_duration','transition_duration') and type(v) is not int: raise ValueError(k+' must be an integer')
    if c['silence_behaviour'] not in ('black','freeze','continue'): raise ValueError('silence_behaviour must be black, freeze or continue')
    for k in ('audio_source','preset_directory'):
        if not isinstance(c[k],str) or not c[k].strip(): raise ValueError(k+' must be a nonempty string')

def command(*args):
    return subprocess.check_output(args, text=True).strip()

COMMAND_PACKAGES = {
    'pactl': 'libpulse',
    'projectM-pulseaudio': 'projectm-pulseaudio',
    'ffmpeg': 'ffmpeg',
    'xdotool': 'xdotool',
    'wmctrl': 'wmctrl',
}
MODULE_PACKAGES = {'Xlib': 'python-xlib'}

def dependencies(names, modules=()):
    missing = [COMMAND_PACKAGES[n] for n in names if not shutil.which(n)]
    for module in modules:
        try:
            importlib.import_module(module)
        except ImportError:
            missing.append(MODULE_PACKAGES[module])
    if missing:
        packages = ' '.join(dict.fromkeys(missing))
        raise RuntimeError(
            'Missing required packages:\n' + packages +
            '\n\nInstall on Arch Linux using:\n' +
            'sudo pacman -S --needed ' + packages
        )

def stop_process(p):
    if p is not None and p.poll() is None:
        p.terminate()
        try: p.wait(timeout=3)
        except subprocess.TimeoutExpired: p.kill(); p.wait()

def main():
    parser=argparse.ArgumentParser(description='ProjectM visualizer with system audio silence detection (X11)')
    parser.add_argument('--version',action='version',version='1.3')
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--show-config',action='store_true')
    group.add_argument('--reset-config',action='store_true')
    group.add_argument('--list-audio-devices',action='store_true')
    group.add_argument('--settings',action='store_true',help='Print configuration file location')
    parser.add_argument('--fullscreen',action='store_true')
    parser.add_argument('--audio-source')
    args=parser.parse_args()
    if args.reset_config:
        if input('Reset configuration to defaults? [y/N] ').lower()=='y': save_config(DEFAULTS); print(CONFIG)
        return
    if args.list_audio_devices:
        dependencies(['pactl']); print(command('pactl','list','short','sources')); return
    c=load_config()
    if args.settings: print(CONFIG); return
    if args.show_config: print(json.dumps(c,indent=4)); return
    if args.fullscreen: c['fullscreen']=True
    if args.audio_source: c['audio_source']=args.audio_source
    validate(c)
    required = ['pactl', 'projectM-pulseaudio', 'ffmpeg', 'xdotool']
    if c['fullscreen']:
        required.append('wmctrl')
    dependencies(required, modules=['Xlib'])
    if not os.environ.get('DISPLAY') or os.environ.get('XDG_SESSION_TYPE')=='wayland': raise RuntimeError('An X11 desktop session is required')
    from Xlib import X, display, error
    source=c['audio_source']
    if source=='auto': source=command('pactl','get-default-sink')+'.monitor'
    sources=[line.split()[1] for line in command('pactl','list','short','sources').splitlines() if len(line.split())>1]
    if source not in sources: raise RuntimeError('Audio source unavailable: '+source)
    # Isolate ProjectM configuration from the user's normal installation.
    package_config=Path('/usr/share/projectM/config.inp')
    if not package_config.is_file(): raise RuntimeError('ProjectM default config not found: '+str(package_config))
    base=package_config.read_text()
    overrides={'FPS':c['fps'],'Fullscreen':str(c['fullscreen']).lower(),'Window Width':c['window_width'],'Window Height':c['window_height'],'Preset Duration':c['preset_duration'],'Smooth Transition Duration':c['transition_duration']}
    if c['preset_directory']!='auto':
        preset=Path(c['preset_directory']).expanduser().resolve()
        if not preset.is_dir(): raise ValueError('Preset directory does not exist')
        overrides['Preset Path']=str(preset)
    import re
    for key,value in overrides.items():
        pattern=r'(?m)^\s*'+re.escape(key)+r'\s*=.*$'
        base,n=re.subn(pattern,lambda _:f'{key} = {value}',base)
        if not n: base+=f'\n{key} = {value}\n'
    p=audio=d=overlay=None
    frozen=False
    stop=threading.Event()
    lock=threading.Lock()
    last_sound=time.monotonic()
    sound_since=None
    threshold=32768*10**(c['silence_threshold']/20)
    def read_audio():
        nonlocal last_sound,sound_since
        while not stop.is_set():
            data=audio.stdout.read(3840)
            if not data: break
            samples=array('h',data[:len(data)//2*2])
            if sys.byteorder!='little': samples.byteswap()
            now=time.monotonic()
            with lock:
                if samples and max(map(abs,samples))>threshold:
                    if sound_since is None: sound_since=now
                    last_sound=now
                else: sound_since=None
    def interrupt(*_): stop.set()
    signal.signal(signal.SIGTERM,interrupt)
    signal.signal(signal.SIGINT,interrupt)
    with tempfile.TemporaryDirectory(prefix='openflexos-projectm-') as home:
        conf=Path(home)/'.projectM'; conf.mkdir(); (conf/'config.inp').write_text(base)
        env=os.environ.copy(); env['HOME']=home; env['PULSE_SOURCE']=source
        env['XAUTHORITY']=os.environ.get('XAUTHORITY') or str(Path.home()/'.Xauthority')
        # Preserve original runtime directory and audio authentication where available.
        cookie=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'pulse'/'cookie'
        if cookie.is_file(): env.setdefault('PULSE_COOKIE',str(cookie))
        try:
            p=subprocess.Popen(['projectM-pulseaudio'],env=env)
            wid=None
            for _ in range(100):
                if stop.is_set() or p.poll() is not None: break
                r=subprocess.run(['xdotool','search','--onlyvisible','--pid',str(p.pid)],capture_output=True,text=True)
                if r.stdout.strip():
                    for candidate in r.stdout.splitlines():
                        name=subprocess.run(['xdotool','getwindowname',candidate],capture_output=True,text=True)
                        if name.stdout.strip()=='projectM':
                            wid=int(candidate); break
                    if wid is not None: break
                time.sleep(.1)
            if stop.is_set(): return
            if wid is None: raise RuntimeError('ProjectM window not found')
            # Request fullscreen through the X11 window manager.
            if c['fullscreen']:
                subprocess.run(['wmctrl', '-i', '-r', hex(wid), '-b', 'add,fullscreen'], check=True)
            # ProjectM 3 can choose its own source, so explicitly route its capture stream.
            for _ in range(30):
                streams=json.loads(command('pactl','-f','json','list','source-outputs'))
                matches=[s for s in streams if str(s.get('properties',{}).get('application.process.id'))==str(p.pid)]
                if matches:
                    for s in matches: subprocess.run(['pactl','move-source-output',str(s['index']),source],check=True)
                    break
                if stop.wait(.1): return
            else: raise RuntimeError('Could not identify ProjectM audio stream')
            print('Audio source:',source,flush=True)
            if not c['silence_detection'] or c['silence_behaviour']=='continue':
                while p.poll() is None and not stop.wait(.2): pass
                return
            d=display.Display(); window=d.create_resource_object('window',wid)
            if c['silence_behaviour']=='black':
                from Xlib.ext import shape
                if not d.has_extension('SHAPE'):
                    raise RuntimeError('X11 SHAPE extension required for click-through black screen')
                # Qt exposes the OpenGL surface as a native child window.
                renderer=None
                for _ in range(50):
                    candidates=[]
                    for child in window.query_tree().children:
                        try:
                            attrs=child.get_attributes(); geom=child.get_geometry()
                            if attrs.map_state==X.IsViewable and geom.width>=64 and geom.height>=64:
                                candidates.append((geom.width*geom.height,child))
                        except error.BadWindow: continue
                    if candidates:
                        renderer=max(candidates,key=lambda item:item[0])[1]; break
                    if stop.wait(.1): return
                if renderer is None:
                    print('Warning: rendering child not found; using main window for black overlay',file=sys.stderr,flush=True)
                    renderer=window
                g=renderer.get_geometry()
                overlay=renderer.create_window(0,0,g.width,g.height,0,X.CopyFromParent,X.InputOutput,X.CopyFromParent,background_pixel=d.screen().black_pixel)
                overlay.shape_rectangles(shape.SO.Set,shape.SK.Input,X.YXBanded,0,0,[])
                d.sync()
                print('Black overlay attached to rendering window:',hex(renderer.id),flush=True)
            audio=subprocess.Popen(['ffmpeg','-loglevel','error','-nostdin','-f','pulse','-i',source,'-ac','2','-ar','48000','-f','s16le','-'],stdout=subprocess.PIPE)
            thread=threading.Thread(target=read_audio,daemon=True); thread.start()
            blank=False
            while p.poll() is None and audio.poll() is None and not stop.is_set():
                now=time.monotonic()
                with lock:
                    silent=now-last_sound>=c['silence_delay']
                    ready=sound_since is not None and now-sound_since>=c['resume_delay']
                target=(not ready) if blank else silent
                if target!=blank:
                    if overlay is not None:
                        if target: overlay.map(); overlay.configure(stack_mode=X.Above)
                        else: overlay.unmap()
                    else:
                        p.send_signal(signal.SIGSTOP if target else signal.SIGCONT); frozen=target
                    blank=target
                if overlay is not None:
                    g=renderer.get_geometry(); overlay.configure(width=g.width,height=g.height); d.sync()
                stop.wait(.05)
            if audio.poll() is not None and not stop.is_set(): raise RuntimeError('Audio capture stopped unexpectedly')
        finally:
            stop.set()
            if frozen and p is not None and p.poll() is None: p.send_signal(signal.SIGCONT)
            stop_process(audio)
            if d is not None: d.close()
            stop_process(p)

if __name__=='__main__':
    try: main()
    except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError,ImportError) as exc:
        print('Error:',exc,file=sys.stderr); sys.exit(1)
