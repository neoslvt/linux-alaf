import os
import shutil
import configparser
import subprocess
import time
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

MOUNT_NAME = "Applications"
SYNC_DIR = Path.expanduser(Path(f"~/{MOUNT_NAME}"))
SYSTEM_APPS = Path("/usr/share/applications")
USER_APPS = Path.expanduser(Path("~/.local/share/applications"))
APPIMAGE_STORAGE = Path.expanduser(Path("~/Applications_appimage"))
ICON_CACHE = Path.expanduser(Path("~/.local/share/icons/appimage_icons"))

class AppSyncHandler(FileSystemEventHandler):
    def __init__(self, parent):
        self.parent = parent

    def on_modified(self, event):
        if event.src_path.endswith('.desktop'):
            self.parent.refresh_view()

    def on_created(self, event):
        if event.is_directory or self.parent.ignore_updates: return
        file_path = Path(event.src_path)
        
        if file_path.suffix.lower() in [".deb", ".appimage"]:
            self.wait_for_file(file_path)

        if file_path.suffix == ".deb":
            print(f"[*] Installing package: {file_path.name}")
            subprocess.run(["pkexec", "apt-get", "install", "-y", str(file_path)])
            file_path.unlink()
            self.parent.refresh_view()

        elif file_path.suffix.lower() == ".appimage":
            self.parent.integrate_appimage(file_path)

    def wait_for_file(self, path):
        last_size = -1
        while True:
            try:
                current_size = path.stat().st_size
                if current_size == last_size and current_size > 0:
                    break
                last_size = current_size
                time.sleep(0.7)
            except OSError:
                time.sleep(0.5)

    def on_deleted(self, event):
        if event.is_directory or self.parent.ignore_updates: return
        if str(SYNC_DIR) in event.src_path:
            self.parent.handle_uninstall(Path(event.src_path).name)

class AppManager:
    def __init__(self):
        self.ignore_updates = False
        self.last_refresh = 0
        ICON_CACHE.mkdir(parents=True, exist_ok=True)

    def extract_appimage_icon(self, binary_path):
        icon_path_final = ICON_CACHE / f"{binary_path.stem}.png"
        
        try:
            subprocess.run(
                [str(binary_path), "--appimage-extract"],
                cwd="/tmp", capture_output=True, check=False
            )
            
            source_icon = Path("/tmp/squashfs-root/.DirIcon")
            if not source_icon.exists():
                icons = list(Path("/tmp/squashfs-root").glob("*.png")) + \
                        list(Path("/tmp/squashfs-root").glob("*.svg"))
                if icons: source_icon = icons[0]

            if source_icon.exists():
                shutil.copy2(source_icon, icon_path_final)
                return str(icon_path_final)
        finally:
            if Path("/tmp/squashfs-root").exists():
                shutil.rmtree("/tmp/squashfs-root")
        
        return "application-x-executable"

    def integrate_appimage(self, file_path):
        print(f"[*] Integrating AppImage: {file_path.name}")
        APPIMAGE_STORAGE.mkdir(parents=True, exist_ok=True)
        dest_binary = APPIMAGE_STORAGE / file_path.name
        
        shutil.copy2(str(file_path), str(dest_binary))
        file_path.unlink()
        dest_binary.chmod(0o755)

        icon_source = self.extract_appimage_icon(dest_binary)

        app_name = dest_binary.stem.replace('-', ' ').replace('_', ' ').title()
        desktop_file = USER_APPS / f"appimage_{dest_binary.stem}.desktop"
        
        content = f"""[Desktop Entry]
Type=Application
Name={app_name}
Exec="{dest_binary}"
Icon={icon_source}
Terminal=false
Categories=Utility;
"""
        with open(desktop_file, "w") as f:
            f.write(content)
        
        print(f"[+] App entry and icon registered: {app_name}")
        self.refresh_view()

    def handle_uninstall(self, app_name):
        if time.time() - self.last_refresh < 2: return
        print(f"[-] Uninstalling system-wide: {app_name}")
        
        for folder in [USER_APPS, SYSTEM_APPS]:
            for dt_file in folder.glob("*.desktop"):
                try:
                    config = configparser.ConfigParser(interpolation=None, strict=False)
                    config.read(dt_file, encoding='utf-8')
                    if config.get('Desktop Entry', 'Name', fallback='') == app_name:
                        exec_val = config.get('Desktop Entry', 'Exec', fallback='')
                        
                        if str(APPIMAGE_STORAGE) in exec_val:
                            path_str = exec_val.split('"')[1] if '"' in exec_val else exec_val.split()[0]
                            if os.path.exists(path_str): os.remove(path_str)
                            ic_file = ICON_CACHE / f"{Path(path_str).stem}.png"
                            if ic_file.exists(): ic_file.unlink()
                        else:
                            subprocess.run(["pkexec", "apt-get", "purge", "-y", dt_file.stem])
                        
                        if dt_file.parent == USER_APPS: dt_file.unlink()
                        return
                except: continue

    def refresh_view(self):
        self.ignore_updates = True
        self.last_refresh = time.time()
        print("[*] Refreshing Applications view...")
        
        for item in SYNC_DIR.iterdir():
            if item.is_file(): item.unlink()
            
        for folder in [SYSTEM_APPS, USER_APPS]:
            if not folder.exists(): continue
            for dt_file in folder.glob("*.desktop"):
                try:
                    config = configparser.ConfigParser(interpolation=None, strict=False)
                    config.read(dt_file, encoding='utf-8')
                    if config.get('Desktop Entry', 'NoDisplay', fallback='false').lower() == 'true': continue
                    
                    name = config.get('Desktop Entry', 'Name').replace('/', '-')
                    launcher = SYNC_DIR / name
                    shutil.copy2(dt_file, launcher)
                    launcher.chmod(0o755)
                except: continue
        self.ignore_updates = False

def main():
    for p in [SYNC_DIR, APPIMAGE_STORAGE, USER_APPS, ICON_CACHE]: 
        p.mkdir(parents=True, exist_ok=True)
    
    mgr = AppManager()
    handler = AppSyncHandler(mgr)
    mgr.refresh_view()
    
    observer = Observer()
    observer.schedule(handler, str(SYNC_DIR), recursive=False)
    observer.schedule(handler, str(SYSTEM_APPS), recursive=False)
    observer.schedule(handler, str(USER_APPS), recursive=False)
    
    observer.start()
    print(f"--- Monitoring {SYNC_DIR} ---")
    try:
        while True: time.sleep(1)
    except KeyboardInterrupt:
        mgr.ignore_updates = True
        observer.stop()
        for item in SYNC_DIR.iterdir(): 
            if item.is_file(): item.unlink()
    observer.join()

if __name__ == "__main__":
    main()