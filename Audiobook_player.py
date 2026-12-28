# -*- coding: utf-8 -*-
"""
Аудиокнига — плеер аудиокниг 1by1. Python 3 + tkinter + MCI (winmm), без зависимостей.
Запуск:  pythonw.exe Audiobook_player.py [папка_или_файл.mp3]
Клавиши: Пробел — пауза/play · Enter — играть выбранное ·
         Del — в корзину · F5 — обновить · Ctrl+O — открыть папку · Esc — стоп
Данные:  Audiobook_player.json рядом с программой (портативно).
"""
import os, sys, re, json, time, ctypes, subprocess, winreg, queue, threading
import hashlib, base64, struct
from ctypes import wintypes
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

TITLE   = "Аудиокнига"
MUTEX   = "AudiobookPlayer_9F3A2C"
APPID   = "AudiobookPlayer.1"
AUDIO   = (".mp3", ".wav", ".wma")
PROGID  = "AudiobookPlayer.audio"
APP_REG_NAME = "AudiobookPlayer"
ICO_NAME = "Audiobook_player.ico"

# ---------------- палитра «бумага» ----------------
PAPER="#f3ead7"; PANEL="#e9dec4"; INK="#3d3427"; MUTED="#9a8c72"
ACCENT="#9c5a24"; SEL="#e2d1a8"; BAR_BG="#ddd0ae"; DONE="#a89a80"

user32   = ctypes.WinDLL("user32", use_last_error=True)
shell32  = ctypes.WinDLL("shell32")
winmm    = ctypes.WinDLL("winmm")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------- MCI ----------------
winmm.mciSendStringW.argtypes=[wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, wintypes.HWND]
winmm.mciSendStringW.restype=ctypes.c_int
winmm.mciGetErrorStringW.argtypes=[wintypes.DWORD, wintypes.LPWSTR, wintypes.UINT]

def mci(cmd):
    return winmm.mciSendStringW(cmd, None, 0, None)

def mci_q(cmd):
    b=ctypes.create_unicode_buffer(256)
    e=winmm.mciSendStringW(cmd, b, 256, None)
    return b.value.strip() if e==0 else ""

def mci_err(e):
    b=ctypes.create_unicode_buffer(256)
    winmm.mciGetErrorStringW(e, b, 256)
    return b.value or ("код %d"%e)

# ---------------- Win32: один экземпляр / drop / jumplist ----------------
WM_COPYDATA=0x004A; WM_DROPFILES=0x0233; WM_QUERYENDSESSION=0x0011
WM_ENDSESSION=0x0016; WM_POWERBROADCAST=0x0218; PBT_APMSUSPEND=0x0004
WM_HOTKEY=0x0312; GWLP_WNDPROC=-4
SMTO_BLOCK=0x0001; SMTO_ABORTIFHUNG=0x0002; SEND_MSG_TIMEOUT=3000
VK_MEDIA_NEXT_TRACK=0xB0; VK_MEDIA_PREV_TRACK=0xB1
VK_MEDIA_STOP=0xB2; VK_MEDIA_PLAY_PAUSE=0xB3
LRESULT=ctypes.c_ssize_t; WPARAM=ctypes.c_size_t; LPARAM=ctypes.c_ssize_t
WNDPROC=ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

class COPYDATASTRUCT(ctypes.Structure):
    _fields_=[("dwData",ctypes.c_void_p),("cbData",wintypes.DWORD),("lpData",ctypes.c_void_p)]

user32.FindWindowW.argtypes=[wintypes.LPCWSTR, wintypes.LPCWSTR]; user32.FindWindowW.restype=wintypes.HWND
user32.SendMessageW.argtypes=[wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]; user32.SendMessageW.restype=LRESULT
user32.SendMessageTimeoutW.argtypes=[wintypes.HWND, wintypes.UINT, WPARAM, LPARAM,
                                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype=LRESULT
user32.RegisterHotKey.argtypes=[wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype=wintypes.BOOL
user32.UnregisterHotKey.argtypes=[wintypes.HWND, ctypes.c_int]; user32.UnregisterHotKey.restype=wintypes.BOOL
user32.CallWindowProcW.argtypes=[WNDPROC, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]; user32.CallWindowProcW.restype=LRESULT
user32.MessageBoxW.argtypes=[wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
user32.MessageBoxW.restype=ctypes.c_int
user32.GetParent.argtypes=[wintypes.HWND]; user32.GetParent.restype=wintypes.HWND
user32.GetWindowTextW.argtypes=[wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.DefWindowProcW.argtypes=[wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]; user32.DefWindowProcW.restype=LRESULT
shell32.DragAcceptFiles.argtypes=[wintypes.HWND, wintypes.BOOL]
shell32.DragQueryFileW.argtypes=[wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
shell32.DragFinish.argtypes=[wintypes.HANDLE]
kernel32.CreateMutexW.argtypes=[wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]; kernel32.CreateMutexW.restype=wintypes.HANDLE

try:
    _SetLongPtr=user32.SetWindowLongPtrW
    _SetLongPtr.argtypes=[wintypes.HWND, ctypes.c_int, WNDPROC]; _SetLongPtr.restype=WNDPROC
except AttributeError:
    _SetLongPtr=user32.SetWindowLongW
    _SetLongPtr.argtypes=[wintypes.HWND, ctypes.c_int, WNDPROC]; _SetLongPtr.restype=WNDPROC

def send_to_existing(path):
    # Первый экземпляр может стартовать медленно (антивирус, сетевой диск) —
    # ждём окно до 15 секунд.
    for _ in range(150):
        h=user32.FindWindowW(None, TITLE)
        if h:
            buf=ctypes.create_unicode_buffer((path or "")+"\0")
            cds=COPYDATASTRUCT(None, ctypes.sizeof(buf), ctypes.addressof(buf))
            res=ctypes.c_size_t(0)
            ok=user32.SendMessageTimeoutW(h, WM_COPYDATA, 0, ctypes.addressof(cds),
                                          SMTO_BLOCK|SMTO_ABORTIFHUNG, SEND_MSG_TIMEOUT,
                                          ctypes.byref(res))
            return bool(ok)
        time.sleep(0.1)
    return False

def notify_existing_timeout():
    try:
        user32.MessageBoxW(None,
            "Первый экземпляр не отвечает или ещё запускается.\n\n"
            "Подождите немного или закройте его через Диспетчер задач и запустите снова.",
            TITLE, 0x00000030)      # MB_OK | MB_ICONWARNING
    except Exception: pass

class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_=[("hwnd",wintypes.HWND),("wFunc",wintypes.UINT),("pFrom",wintypes.LPCWSTR),
              ("pTo",wintypes.LPCWSTR),("fFlags",ctypes.c_ushort),("fAnyOperationsAborted",wintypes.BOOL),
              ("hNameMappings",ctypes.c_void_p),("lpszProgressTitle",wintypes.LPCWSTR)]

def recycle(path):
    buf=ctypes.create_unicode_buffer(path+"\0")      # двойной \0
    op=SHFILEOPSTRUCTW(None, 3, ctypes.cast(buf, wintypes.LPCWSTR), None,
                       0x40|0x10|0x4|0x400, False, None, None)  # ALLOWUNDO|NOCONFIRM|SILENT|NOERRORUI
    return shell32.SHFileOperationW(ctypes.byref(op))==0 and not op.fAnyOperationsAborted

def recent_docs(path):
    try: shell32.SHAddToRecentDocs(2, path)
    except Exception: pass

# ---------------- утилиты ----------------
def natural_key(s):
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", s)]

def fmt(ms):
    if ms is None or ms<0: return "--:--"
    s=int(ms//1000); h,s=divmod(s,3600); m,s=divmod(s,60)
    return ("%d:%02d:%02d"%(h,m,s)) if h else ("%d:%02d"%(m,s))

def is_audio(p): return os.path.splitext(p)[1].lower() in AUDIO

def is_book_folder(path):
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_file() and is_audio(e.name): return True
                except OSError: pass
    except Exception: pass
    return False

def program_dir():
    return os.path.dirname(os.path.abspath(sys.executable if getattr(sys,"frozen",False) else __file__))

def data_dir():
    d=program_dir()
    try:
        t=os.path.join(d,".wtest"); open(t,"w").close(); os.remove(t); return d
    except Exception:
        d=os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "AudiobookPlayer")
        os.makedirs(d, exist_ok=True); return d

def stable_icon_file():
    # Иконка рядом с exe/скриптом — путь не исчезает после выхода (в отличие от _MEIPASS).
    cands=[os.path.join(program_dir(),ICO_NAME)]
    if not getattr(sys,"frozen",False):
        try: cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),ICO_NAME))
        except Exception: pass
    for c in cands:
        try:
            if os.path.isfile(c): return c
        except Exception: pass
    return ""

def _extract_exe_icon():
    """Достаёт иконку, встроенную в собранный exe (--icon), во временный .ico,
    чтобы Tk мог показать её в окне даже без внешнего файла рядом с exe."""
    if not getattr(sys,"frozen",False):
        return ""
    try:
        exe=sys.executable
        tmp=os.environ.get("TEMP") or os.environ.get("TMP") or "."
        target=os.path.join(tmp,"AudiobookPlayer_embedded.ico")
        try:
            if (os.path.isfile(target) and os.path.getsize(target)>0 and
                    os.path.getmtime(target)>=os.path.getmtime(exe)):
                return target
        except Exception: pass
        k=ctypes.WinDLL("kernel32", use_last_error=True)
        k.LoadLibraryExW.argtypes=[wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
        k.LoadLibraryExW.restype=wintypes.HMODULE
        k.FindResourceW.argtypes=[wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
        k.FindResourceW.restype=ctypes.c_void_p
        k.LoadResource.argtypes=[wintypes.HMODULE, ctypes.c_void_p]
        k.LoadResource.restype=ctypes.c_void_p
        k.LockResource.argtypes=[ctypes.c_void_p]; k.LockResource.restype=ctypes.c_void_p
        k.SizeofResource.argtypes=[wintypes.HMODULE, ctypes.c_void_p]
        k.SizeofResource.restype=wintypes.DWORD
        k.FreeLibrary.argtypes=[wintypes.HMODULE]; k.FreeLibrary.restype=wintypes.BOOL
        RT_ICON=3; RT_GROUP_ICON=14
        def mid(i): return ctypes.c_void_p(i & 0xFFFF)
        def load_res(h, name, typ):
            r=k.FindResourceW(h, mid(name), mid(typ))
            if not r: return None
            size=k.SizeofResource(h, r)
            ptr=k.LockResource(k.LoadResource(h, r))
            if not ptr or not size: return None
            return ctypes.string_at(ptr, size)
        h=k.LoadLibraryExW(exe, None, 0x00000002)   # LOAD_LIBRARY_AS_DATAFILE
        if not h: return ""
        try:
            found=[]
            ENUMPROC=ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p)
            def _cb(hmod, typ, name):
                found.append((name or 0) & 0xFFFF); return False
            cb=ENUMPROC(_cb)
            k.EnumResourceNamesW.argtypes=[wintypes.HMODULE, ctypes.c_void_p, ENUMPROC, ctypes.c_void_p]
            k.EnumResourceNamesW.restype=wintypes.BOOL
            k.EnumResourceNamesW(h, mid(RT_GROUP_ICON), cb, None)
            for gid in found:
                grp=load_res(h, gid, RT_GROUP_ICON)
                if not grp or len(grp)<6: continue
                reserved,typ,count=struct.unpack_from("<HHH", grp, 0)
                if typ!=1 or count<1: continue
                entries=[]; blobs=[]; ok=True; off=6
                for _ in range(count):
                    if off+14>len(grp): ok=False; break
                    w,hh,cc,res,planes,bits,nbytes,iconid=struct.unpack_from("<BBBBHHIH", grp, off)
                    off+=14
                    img=load_res(h, iconid, RT_ICON)
                    if img is None or len(img)!=nbytes: ok=False; break
                    entries.append((w,hh,cc,res,planes,bits,len(img))); blobs.append(img)
                if not ok or not blobs: continue
                data=bytearray(struct.pack("<HHH",0,1,len(entries)))
                offset=6+16*len(entries)
                for w,hh,cc,res,planes,bits,size in entries:
                    data+=struct.pack("<BBBBHHII",w,hh,cc,res,planes,bits,size,offset)
                    offset+=size
                for b in blobs: data+=b
                t=target+".tmp"
                with open(t,"wb") as f: f.write(data)
                os.replace(t, target)
                return target
        finally:
            k.FreeLibrary(h)
    except Exception:
        pass
    return ""

def icon_file():
    p=stable_icon_file()
    if p: return p
    meipass=getattr(sys,"_MEIPASS",None)
    if meipass:
        try:
            p=os.path.join(meipass,ICO_NAME)
            if os.path.isfile(p): return p
        except Exception: pass
    return _extract_exe_icon()

def sh_assoc_changed():
    try: shell32.SHChangeNotify(0x08000000, 0, None, None)   # SHCNE_ASSOCCHANGED
    except Exception: pass

# ---------------- UserChoice: назначение программы по умолчанию (Win 10/11) ----------------
_advapi32=ctypes.WinDLL("advapi32", use_last_error=True)
_advapi32.OpenProcessToken.argtypes=[wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_advapi32.OpenProcessToken.restype=wintypes.BOOL
_advapi32.GetTokenInformation.argtypes=[wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_advapi32.GetTokenInformation.restype=wintypes.BOOL
_advapi32.ConvertSidToStringSidW.argtypes=[ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
_advapi32.ConvertSidToStringSidW.restype=wintypes.BOOL
kernel32.GetCurrentProcess.argtypes=[]; kernel32.GetCurrentProcess.restype=wintypes.HANDLE
kernel32.CloseHandle.argtypes=[wintypes.HANDLE]; kernel32.CloseHandle.restype=wintypes.BOOL
kernel32.LocalFree.argtypes=[ctypes.c_void_p]; kernel32.LocalFree.restype=ctypes.c_void_p
shell32.SHChangeNotify.argtypes=[ctypes.c_long, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
shell32.SHChangeNotify.restype=None

def current_user_sid():
    try:
        tok=wintypes.HANDLE()
        if _advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(tok)):
            try:
                size=wintypes.DWORD(0)
                _advapi32.GetTokenInformation(tok, 1, None, 0, ctypes.byref(size))
                if size.value:
                    buf=ctypes.create_string_buffer(size.value)
                    if _advapi32.GetTokenInformation(tok, 1, buf, size, ctypes.byref(size)):
                        psid=ctypes.c_void_p.from_buffer(buf).value
                        s=wintypes.LPWSTR()
                        if _advapi32.ConvertSidToStringSidW(ctypes.c_void_p(psid), ctypes.byref(s)):
                            try: return s.value.lower()
                            finally: kernel32.LocalFree(ctypes.cast(s, ctypes.c_void_p))
            finally:
                kernel32.CloseHandle(tok)
    except Exception:
        pass
    try:
        out=subprocess.run(["whoami","/user"], capture_output=True, text=True,
                           encoding="mbcs", creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).stdout
        m=re.search(r"(S-1-[0-9\-]+)", out)
        if m: return m.group(1).lower()
    except Exception:
        pass
    return ""

_UX_CACHE=None
def user_experience():
    global _UX_CACHE
    if _UX_CACHE: return _UX_CACHE
    needle="User Choice set via Windows User Experience".encode("utf-16-le")
    root=os.environ.get("SystemRoot", r"C:\Windows")
    for p in (os.path.join(root,"SysWOW64","Shell32.dll"),
              os.path.join(root,"System32","Shell32.dll")):
        try:
            with open(p,"rb") as f: data=f.read(8*1024*1024)
            i=data.find(needle)
            if i>=0:
                j=data.find("}".encode("utf-16-le"), i)
                if j>i:
                    _UX_CACHE=data[i:j+2].decode("utf-16-le", errors="ignore")
                    return _UX_CACHE
        except Exception: pass
    _UX_CACHE="User Choice set via Windows User Experience {D18B6DD5-6124-4341-9318-804003BAFA0B}"
    return _UX_CACHE

def _u32(x): return x & 0xFFFFFFFF
def _shr(x, n): return (x & 0xFFFFFFFF) >> n
def _gl(b, i): return int.from_bytes(b[i:i+4], "little")

def _userchoice_hash_base(base):
    """Хеш UserChoice (Windows 8/10/11). Алгоритм сверен с хешем, созданным
    самой Windows: для .mp3 на этой машине совпадает байт-в-байт."""
    data=base.encode("utf-16-le")+b"\x00\x00"
    md5=hashlib.md5(data).digest()
    lb=len(data)
    length=(1 if (lb & 4)==0 else 0)+_shr(lb, 2)-1
    if length<=1: return ""
    out=bytearray(16)
    cache=0; oh1=0; pdata=0
    md51=_u32((_gl(md5,0)|1)+0x69FB0000)
    md52=_u32((_gl(md5,4)|1)+0x13DB0000)
    counter=_shr(length-2,1)+1
    while counter:
        r0=_u32(_gl(data,pdata)+oh1); r1=_gl(data,pdata+4); pdata+=8
        r2=_u32(r0*md51-0x10FA9605*_shr(r0,16))
        r2=_u32(0x79F8A395*r2+0x689B6B9F*_shr(r2,16))
        r3=_u32(0xEA970001*r2-0x3C101569*_shr(r2,16))
        r4=_u32(r3+r1); r5=_u32(cache+r3)
        r6=_u32(r4*md52-0x3CE8EC25*_shr(r4,16))
        r6=_u32(0x59C3AF2D*r6-0x2232E0F1*_shr(r6,16))
        oh1=_u32(0x1EC90001*r6+0x35BD1EC9*_shr(r6,16))
        cache=_u32(r5+oh1); counter-=1
    out[0:4]=struct.pack("<I",oh1); out[4:8]=struct.pack("<I",cache)
    cache=0; oh1=0; pdata=0
    md51=_u32(_gl(md5,0)|1); md52=_u32(_gl(md5,4)|1)
    counter=_shr(length-2,1)+1
    while counter:
        r0=_u32(_gl(data,pdata)+oh1); pdata+=8
        r1=_u32(r0*md51)
        r1=_u32(0xB1110000*r1-0x30674EEF*_shr(r1,16))
        r2=_u32(0x5B9F0000*r1-0x78F7A461*_shr(r1,16))
        r2=_u32(0x12CEB96D*_shr(r2,16)-0x46930000*r2)
        r3=_u32(0x1D830000*r2+0x257E1D83*_shr(r2,16))
        r4=_u32(md52*_u32(r3+_gl(data,pdata-4)))
        r4=_u32(0x16F50000*r4-0x5D8BE90B*_shr(r4,16))
        r5=_u32(0x96FF0000*r4-0x2C7C6901*_shr(r4,16))
        r5=_u32(0x2B890000*r5+0x7C932B89*_shr(r5,16))
        oh1=_u32(0x9F690000*r5-0x405B6097*_shr(r5,16))
        cache=_u32(oh1+cache+r3); counter-=1
    out[8:12]=struct.pack("<I",oh1); out[12:16]=struct.pack("<I",cache)
    h1=_gl(out,8)^_gl(out,0); h2=_gl(out,12)^_gl(out,4)
    return base64.b64encode(struct.pack("<II",h1,h2)).decode()

def userchoice_hash(ext, sid, progid, when=None):
    if when is None:
        when=datetime.now().replace(second=0, microsecond=0)
    ft=int((when.timestamp()+11644473600)*10**7)
    hexdt="%08x%08x"%(ft>>32, ft & 0xFFFFFFFF)
    return _userchoice_hash_base((ext+sid+progid+hexdt+user_experience()).lower())

# ---------------- длительность mp3 без тегов: Xing или CBR-оценка ----------------
_BR={(3,1):[0,32,40,48,56,64,80,96,112,128,160,192,224,256,320],
     (2,1):[0,8,16,24,32,40,48,56,64,80,96,112,128,144,160]}
_SR={3:[44100,48000,32000], 2:[22050,24000,16000], 0:[11025,12000,8000]}
_dur_cache={}

def mp3_duration(path):
    try:
        st=os.stat(path); key=(st.st_mtime_ns, st.st_size)
        c=_dur_cache.get(path)
        if c and c[0]==key: return c[1]
        ms=_mp3_duration_raw(path, st.st_size)
        _dur_cache[path]=(key, ms); return ms
    except Exception:
        return 0

def _mp3_duration_raw(path, size):
    with open(path,"rb") as f:
        head=f.read(256*1024)
        f.seek(max(0,size-128)); tail=f.read(128)
    off=0
    if head[:3]==b"ID3" and len(head)>10:
        s=(head[6]&0x7f)<<21|(head[7]&0x7f)<<14|(head[8]&0x7f)<<7|(head[9]&0x7f)
        off=10+s
    n=len(head); frame=None
    while off+4<=n:
        if head[off]==0xFF and (head[off+1]&0xE0)==0xE0:
            b1,b2=head[off+1],head[off+2]
            ver=(b1>>3)&3; layer=(b1>>1)&3
            if layer==1 and ver in (0,2,3):
                bi=(b2>>4)&0xF; si=(b2>>2)&3
                if 0<bi<15 and si!=3:
                    frame=(off,ver,b2,head[off+3]); break
        off+=1
    if not frame: return 0
    off,ver,b2,b3=frame
    vkey=3 if ver==3 else 2
    br=_BR[(vkey,1)][(b2>>4)&0xF]; sr=_SR[ver][(b2>>2)&3]
    spf=1152 if ver==3 else 576; mono=((b3>>6)&3)==3
    side=(32 if not mono else 17) if ver==3 else (17 if not mono else 9)
    x=off+4+side
    if head[x:x+4] in (b"Xing", b"Info"):
        flags=int.from_bytes(head[x+4:x+8],"big")
        if flags&1:
            frames=int.from_bytes(head[x+8:x+12],"big")
            return int(frames*spf*1000/sr)
    audio=size-off-(128 if tail[:3]==b"TAG" else 0)
    return int(audio*8/br) if br else 0

# ================= приложение =================
class App:
    def __init__(self, arg):
        try: ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception: pass
        self.root=tk.Tk(); self.root.title(TITLE)
        self.root.geometry("1000x640"); self.root.minsize(780,430)
        self.root.configure(bg=PAPER)
        self._set_window_icon(self.root)
        try: shell32.SetCurrentProcessExplicitAppUserModelID(APPID)
        except Exception: pass

        self.dir=data_dir(); self.data_path=os.path.join(self.dir,"Audiobook_player.json")
        self.data=self._load_data()
        try: self._ui_font=max(7, min(24, int(self.data["settings"].get("font_size",10))))
        except Exception: self._ui_font=10
        self._font_save_job=None; self._flash_job=None
        self.folder=None; self.files=[]; self.durs=[]; self.index=-1
        self.state="stopped"; self.pos=0; self.length=0; self._mci_len=0
        self._drag=False

        self._style(); self._build_ui(); self._bind_keys()
        self.root.update_idletasks()
        self._hook_win32()
        self._fill_drives()

        g=self.data["settings"].get("geometry")
        if g:
            try: self.root.geometry(g)
            except Exception: pass
        v=int(self.data["settings"].get("volume",70))
        self.vol.set(v)
        self.vol_lbl.configure(text="%d%%"%v)

        start_folder=None; start_file=None; autoplay=False
        if arg:
            if os.path.isdir(arg): start_folder=arg
            elif os.path.isfile(arg): start_folder=os.path.dirname(arg); start_file=arg; autoplay=True
        if not start_folder: start_folder=self.data["settings"].get("last") or program_dir()
        if os.path.isdir(start_folder):
            self.load_book(start_folder, start_file, autoplay=autoplay)
        self.root.after(250, self._tick)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- данные ----------
    def _load_data(self):
        d={"books":{}, "recent":[], "settings":{"volume":70,"geometry":"","last":"","split":260}}
        try:
            with open(self.data_path, encoding="utf-8") as f: d.update(json.load(f))
        except Exception: pass
        d.setdefault("books",{}); d.setdefault("recent",[]); d.setdefault("settings",{})
        for b in d["books"].values():
            if isinstance(b,dict):
                b.pop("bookmarks",None)
                b.pop("positions",None)
        last=d["settings"].get("last") or ""
        # last проверяется в той же параллельной пачке и с тем же общим таймаутом,
        # чтобы не получить второй таймаут на старте.
        recent, checked=self._clean_recent_checked(d.get("recent",[]), extra=last)
        d["recent"]=recent
        if last:
            try: lkey=os.path.normcase(os.path.normpath(last))
            except Exception: lkey=""
            # True — книга, False — не книга, None — не успел ответить (считаем книгой).
            ok=checked.get(lkey, True) if lkey else True
            if ok is False:
                d["settings"]["last"]=recent[0] if recent else ""
        return d

    def _clean_recent(self, items, limit=12, timeout=0.35):
        return self._clean_recent_checked(items, limit, timeout)[0]

    def _clean_recent_checked(self, items, limit=12, timeout=0.35, extra=None):
        """Возвращает (отфильтрованный список, {ключ: True/False/None}).
        None — проверка не успела за общий таймаут; такие пути оставляем.
        extra — дополнительный путь (например, last), который проверяется
        в той же пачке, но в результат recent не попадает."""
        cand=[]; seen=set()
        for r in items or []:
            if not isinstance(r,str) or not r: continue
            try: key=os.path.normcase(os.path.normpath(r))
            except Exception: continue
            if key in seen: continue
            seen.add(key); cand.append((key,r))
        all_cand=list(cand)
        if isinstance(extra,str) and extra:
            try: ekey=os.path.normcase(os.path.normpath(extra))
            except Exception: ekey=""
            if ekey and ekey not in seen:
                seen.add(ekey); all_cand.append((ekey,extra))
        if not all_cand: return [], {}
        # Проверяем папки параллельно с общим таймаутом: отключённая сетевая
        # папка не должна задерживать запуск. Не успевшие ответить оставляем.
        q=queue.Queue()
        for key,r in all_cand:
            def worker(p=r,k=key):
                try: q.put((k, bool(is_book_folder(p))))
                except Exception: q.put((k, False))
            threading.Thread(target=worker, daemon=True).start()
        res={}
        deadline=time.monotonic()+timeout
        while len(res)<len(all_cand):
            rem=deadline-time.monotonic()
            if rem<=0: break
            try: k,ok=q.get(timeout=rem); res[k]=ok
            except queue.Empty: break
        out=[]
        for key,r in cand:
            if res.get(key, True):
                out.append(r)
                if len(out)>=limit: break
        checked={key: res.get(key) for key,_ in all_cand}
        return out, checked

    def save(self, ui=True):
        try:
            if ui:
                self.data["settings"]["geometry"]=self.root.geometry()
                try:
                    if self.paned.winfo_ismapped():
                        sp=self.paned.sashpos(0)
                        if sp>=80: self.data["settings"]["split"]=sp
                except Exception: pass
            tmp=self.data_path+".tmp"
            with open(tmp,"w",encoding="utf-8") as f: json.dump(self.data,f,ensure_ascii=False,indent=1)
            os.replace(tmp,self.data_path)
        except Exception as e:
            if ui: self.flash("Не удалось сохранить: %s"%e)

    @staticmethod
    def _normkey(p):
        return os.path.normcase(os.path.normpath(os.path.abspath(p)))

    def _book_key(self, folder):
        key=self._normkey(folder)
        for k in self.data["books"]:
            try:
                if self._normkey(k)==key: return k
            except Exception: pass
        return folder

    def book(self):
        return self.data["books"].setdefault(self._book_key(self.folder), {"file":"","pos":0,"updated":""})

    def _stored_pos(self, b, base):
        try:
            if isinstance(b,dict) and (b.get("file") or "").lower()==base.lower():
                return max(0,int(b.get("pos",0) or 0))
        except Exception: pass
        return 0

    def save_pos(self, ui=True):
        if not self.folder or self.index<0: return
        if self.state=="playing":
            p=self._from_mci(mci_q("status tb position"))
            if p is not None: self.pos=p
        b=self.book(); base=os.path.basename(self.files[self.index])
        b["file"]=base; b["pos"]=self.pos
        b["updated"]=datetime.now().isoformat(timespec="seconds")
        self.data["settings"]["last"]=self.folder
        self.save(ui=ui)

    # ---------- стиль / UI ----------
    def _style(self):
        s=ttk.Style(self.root); s.theme_use("clam")
        s.configure(".", background=PAPER, foreground=INK, fieldbackground=PAPER)
        self._apply_font_style(s)
        s.map("Treeview", background=[("selected",SEL)], foreground=[("selected",INK)])
        s.configure("TPanedwindow", background=PAPER)
        s.configure("Sash", sashthickness=6, gripcount=0, background=BAR_BG)
        s.configure("TScale", background=PAPER, troughcolor=BAR_BG)
        s.configure("Vertical.TScrollbar", background=PANEL, troughcolor=PAPER,
                    bordercolor=PAPER, arrowcolor=INK)

    def _apply_font_style(self, s=None):
        if s is None: s=ttk.Style(self.root)
        sz=self._ui_font
        s.configure("Treeview", background=PAPER, fieldbackground=PAPER, foreground=INK,
                    rowheight=max(18, int(sz*2.6)), borderwidth=0, font=("Segoe UI",sz))
        s.configure("Treeview.Heading", background=PANEL, foreground=INK,
                    font=("Segoe UI",max(8,sz-1),"bold"), relief="flat")

    def _apply_font_size(self, size=None):
        if size is not None:
            self._ui_font=max(7, min(24, int(size)))
        self._apply_font_style()
        try:
            self.tree.tag_configure("cur", font=("Segoe UI",self._ui_font,"bold"))
            self.chapters.tag_configure("cur", font=("Segoe UI",self._ui_font,"bold"))
        except Exception: pass
        if hasattr(self,"tree_hdr_lbl"):
            try: self.tree_hdr_lbl.configure(font=("Segoe UI",max(8,self._ui_font-1),"bold"))
            except Exception: pass

    def _wheel_font(self, e):
        try:
            rx,ry=self.root.winfo_rootx(),self.root.winfo_rooty()
            if not (rx<=e.x_root<rx+self.root.winfo_width() and
                    ry<=e.y_root<ry+self.root.winfo_height()):
                return "break"
            self._apply_font_size(self._ui_font+(1 if e.delta>0 else -1))
            self.data["settings"]["font_size"]=self._ui_font
            if self._font_save_job:
                try: self.root.after_cancel(self._font_save_job)
                except Exception: pass
            self._font_save_job=self.root.after(500, self.save)
        except Exception: pass
        return "break"

    def _btn(self, parent, text, cmd, w=44, font=("Segoe UI Symbol",12)):
        b=tk.Button(parent, text=text, command=cmd, width=w, font=font,
                    bg=PANEL, fg=INK, activebackground=SEL, activeforeground=INK,
                    relief="flat", bd=0, padx=6, pady=4, cursor="hand2")
        b.bind("<Enter>", lambda e:b.configure(bg=SEL))
        b.bind("<Leave>", lambda e:b.configure(bg=PANEL))
        return b

    def _build_ui(self):
        self._tree_syncing=False
        self._tree_next_iid=0
        self._tree_iids={}
        self._tree_paths={}
        self.sync_tree_var=tk.BooleanVar(value=bool(self.data["settings"].get("sync_tree",True)))
        self.mp3_only_var=tk.BooleanVar(value=bool(self.data["settings"].get("mp3_only",True)))
        self.media_keys_var=tk.BooleanVar(value=bool(self.data["settings"].get("media_keys",True)))
        # Пока ассоциация не включена, ничего в реестре не прописываем: иначе
        # Windows при отсутствии выбора сама выбирает наш ProgID из OpenWithProgids.
        # Когда ассоциация включена — обновляем команду/иконку ProgID при каждом старте.
        if self._assoc_is_default():
            try:
                cmd,icon=self._assoc_cmd_icon()
                self._register_app(cmd, icon)
            except Exception: pass
        self.assoc_var=tk.BooleanVar(value=self._assoc_is_default())
        self._scan_gen=0
        self._mp3_cache={}
        self._scan_pending=set()
        self._scan_q=queue.Queue()
        self._menu()
        # транспорт + полоса времени + громкость
        bar=tk.Frame(self.root, bg=PAPER); bar.pack(side="top", fill="x", padx=8, pady=(6,2))
        self.b_prev=self._btn(bar,"⏮",self.prev,3); self.b_prev.pack(side="left")
        self.b_play=self._btn(bar,"▶",self.play_pause,3); self.b_play.pack(side="left",padx=2)
        self.b_stop=self._btn(bar,"⏹",self.stop,3); self.b_stop.pack(side="left")
        self.b_next=self._btn(bar,"⏭",self.next,3); self.b_next.pack(side="left",padx=(2,10))
        self.vol_lbl=tk.Label(bar, text="70%", width=4, bg=PAPER, fg=INK, font=("Segoe UI",9))
        self.vol_lbl.pack(side="right")
        self.vol=tk.IntVar(value=70)
        sc=ttk.Scale(bar, from_=0, to=100, variable=self.vol, command=self._vol_change, length=130)
        sc.pack(side="right", padx=4); sc.bind("<ButtonRelease-1>", lambda e:self.save())
        tk.Label(bar, text="громк.", bg=PAPER, fg=MUTED, font=("Segoe UI",9)).pack(side="right",padx=(0,4))
        self.bar=tk.Canvas(bar, height=24, bg=BAR_BG, highlightthickness=0, cursor="hand2")
        self.bar.pack(side="left", fill="x", expand=True, padx=(2,10))
        self.bar.bind("<Button-1>", self._bar_press); self.bar.bind("<B1-Motion>", self._bar_motion)
        self.bar.bind("<ButtonRelease-1>", self._bar_release)
        self.bar.bind("<MouseWheel>", self._bar_wheel); self.bar.bind("<Configure>", lambda e:self._draw_bar())
        # низ: статус
        st=tk.Frame(self.root, bg=PAPER); st.pack(side="bottom", fill="x", padx=8, pady=(2,4))
        self.info=tk.Label(st, text="", anchor="w", bg=PAPER, fg=MUTED, font=("Segoe UI",9))
        self.info.pack(side="left", fill="x", expand=True)
        self.msg=tk.Label(st, text="", anchor="e", bg=PAPER, fg=ACCENT, font=("Segoe UI",9,"bold"))
        self.msg.pack(side="right")
        # центр: дерево каталогов | список глав
        self.paned=ttk.Panedwindow(self.root, orient="horizontal")
        self.paned.pack(side="top", fill="both", expand=True, padx=8, pady=(2,4))
        lf=tk.Frame(self.paned, bg=PAPER)
        hd=tk.Frame(lf, bg=PAPER); hd.pack(side="top", fill="x", pady=(0,2))
        self.tree_hdr_lbl=tk.Label(hd, text="Каталоги", bg=PAPER, fg=INK,
                                   font=("Segoe UI",max(8,self._ui_font-1),"bold"))
        self.tree_hdr_lbl.pack(side="left")
        self.sync_lbl=tk.Label(hd, text="синхронно" if self.sync_tree_var.get() else "выкл.",
                               bg=PAPER, fg=MUTED, font=("Segoe UI",8))
        self.sync_lbl.pack(side="right")
        self.tree=ttk.Treeview(lf, show="tree", selectmode="browse")
        self.tree.tag_configure("cur", background=SEL, foreground=ACCENT,
                                font=("Segoe UI",self._ui_font,"bold"))
        ts=ttk.Scrollbar(lf, command=self.tree.yview); self.tree.configure(yscrollcommand=ts.set)
        self.tree.pack(side="left", fill="both", expand=True); ts.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewOpen>>", self._tree_open)
        self.tree.bind("<<TreeviewSelect>>", self._tree_select)
        self.tree.bind("<Button-3>", self._tree_menu)
        self.paned.add(lf, weight=1)
        rf=tk.Frame(self.paned, bg=PAPER)
        ch=rf
        self.chapters=ttk.Treeview(ch, columns=("n","name","dur"), show="headings", selectmode="browse")
        for c,t,w,a in (("n","№",46,"e"),("name","Глава",420,"w"),("dur","Время",80,"e")):
            self.chapters.heading(c,text=t); self.chapters.column(c,width=w,anchor=a,stretch=(c=="name"))
        cs=ttk.Scrollbar(ch, command=self.chapters.yview); self.chapters.configure(yscrollcommand=cs.set)
        self.chapters.pack(side="left", fill="both", expand=True); cs.pack(side="right", fill="y")
        self.chapters.tag_configure("cur", background=SEL, font=("Segoe UI",self._ui_font,"bold"))
        self.chapters.tag_configure("done", foreground=DONE)
        self.chapters.tag_configure("bad", foreground=MUTED)
        self.chapters.bind("<Double-1>", self._chapter_dclick)
        self.chapters.bind("<Button-3>", self._chapter_menu)
        self.paned.add(rf, weight=3)
        self._split_pending=int(self.data["settings"].get("split",260))
        self.paned.bind("<Configure>", self._on_paned_configure)

    def _on_paned_configure(self, e):
        if self._split_pending is not None:
            x=self._split_pending; self._split_pending=None
            self._set_split(x, e.width)

    def _set_split(self, x, width=None):
        try:
            w=width if width else self.paned.winfo_width()
            if w<=1: w=1000
            if x<=0: x=260
            self.paned.sashpos(0, max(160, min(x, max(160, w-320))))
        except Exception: pass

    def _menu(self):
        m=tk.Menu(self.root, bg=PAPER, fg=INK, activebackground=SEL, activeforeground=INK, tearoff=0)
        f=tk.Menu(m, tearoff=0, bg=PAPER, fg=INK, activebackground=SEL,
                  postcommand=self._sync_assoc_menus)
        f.add_command(label="Открыть папку…\tCtrl+O", command=self.open_folder)
        f.add_command(label="Открыть файл…", command=self.open_file)
        self.recent_menu=tk.Menu(f, tearoff=0, bg=PAPER, fg=INK, activebackground=SEL)
        f.add_cascade(label="Недавние книги", menu=self.recent_menu)
        f.add_separator()
        f.add_command(label="Экспорт базы (в папку программы)…", command=self.export_db)
        f.add_command(label="Импорт базы…", command=self.import_db)
        f.add_separator()
        f.add_checkbutton(label="Открывать .mp3, .wav, .wma здесь",
                          variable=self.assoc_var, command=self._on_assoc_toggle)
        f.add_separator(); f.add_command(label="Выход", command=self._on_close)
        m.add_cascade(label="Файл", menu=f)
        k=tk.Menu(m, tearoff=0, bg=PAPER, fg=INK, activebackground=SEL)
        k.add_command(label="Обновить папку\tF5", command=self._tree_refresh)
        k.add_command(label="Показать в проводнике", command=self.show_explorer)
        k.add_checkbutton(label="Дерево каталогов следует за книгой", variable=self.sync_tree_var,
                          command=self._on_sync_toggle)
        k.add_checkbutton(label="Только папки с аудио", variable=self.mp3_only_var,
                          command=self._on_mp3_filter_toggle)
        k.add_checkbutton(label="Перехватывать медиа-клавиши", variable=self.media_keys_var,
                          command=self._on_media_keys_toggle)
        k.add_separator()
        k.add_command(label="Удалить выбранный файл в корзину\tDel", command=self.delete_selected)
        m.add_cascade(label="Книга", menu=k)
        h=tk.Menu(m, tearoff=0, bg=PAPER, fg=INK, activebackground=SEL)
        h.add_command(label="Горячие клавиши", command=self.help_keys)
        h.add_command(label="О программе", command=lambda:messagebox.showinfo("О программе",
            TITLE+"\n1by1 для аудиокниг. Python + MCI, офлайн, портативно.\nДанные: "+self.data_path))
        m.add_cascade(label="Справка", menu=h)
        self.root.config(menu=m); self._rebuild_recent()

    def _rebuild_recent(self):
        self.recent_menu.delete(0,"end")
        for p in self.data["recent"][:10]:
            self.recent_menu.add_command(label=p, command=lambda q=p:self.load_book(q))
        if not self.data["recent"]:
            self.recent_menu.add_command(label="(пусто)", state="disabled")

    # ---------- Win32 hook ----------
    def _hook_win32(self):
        hwnd=user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        b=ctypes.create_unicode_buffer(256); user32.GetWindowTextW(hwnd,b,256)
        if b.value!=TITLE:
            h=user32.FindWindowW(None, TITLE)
            if h: hwnd=h
        self._hwnd=hwnd
        # В WndProc нельзя вызывать Tk (root.after и т.п.): при вызове из цикла
        # Tk это роняет Python 3.13. События складываем в очередь, а разбираем
        # в _tick уже в обычном контексте главного потока.
        self._win_events=queue.Queue()
        self._new_proc=WNDPROC(self._wndproc)
        self._old_proc=_SetLongPtr(hwnd, GWLP_WNDPROC, self._new_proc)
        shell32.DragAcceptFiles(hwnd, True)
        self._hotkeys={}
        self._register_hotkeys()

    def _register_hotkeys(self):
        self._unregister_hotkeys()
        if not self.media_keys_var.get(): return
        for hid,vk,fn in ((1, VK_MEDIA_PLAY_PAUSE, self.play_pause),
                          (2, VK_MEDIA_STOP, self.stop),
                          (3, VK_MEDIA_NEXT_TRACK, self.next),
                          (4, VK_MEDIA_PREV_TRACK, self.prev)):
            try:
                if user32.RegisterHotKey(self._hwnd, hid, 0, vk):
                    self._hotkeys[hid]=fn
            except Exception: pass

    def _unregister_hotkeys(self):
        for hid in list(getattr(self,"_hotkeys",{})):
            try: user32.UnregisterHotKey(self._hwnd, hid)
            except Exception: pass
        if hasattr(self,"_hotkeys"): self._hotkeys.clear()

    def _on_media_keys_toggle(self):
        on=bool(self.media_keys_var.get())
        self.data["settings"]["media_keys"]=on
        if on: self._register_hotkeys()
        else: self._unregister_hotkeys()
        self.save()
        self.flash("Медиа-клавиши перехватываются" if on else "Медиа-клавиши не перехватываются")

    def _save_state_now(self):
        # Вызывается из WndProc — только Python/ctypes, без обращения к Tk.
        try:
            if self.folder and self.index>=0: self.save_pos(ui=False)
            else: self.save(ui=False)
        except Exception: pass

    def _drain_win_events(self):
        q=getattr(self,"_win_events",None)
        if not q: return
        while True:
            try: kind,arg=q.get_nowait()
            except queue.Empty: break
            except Exception: break
            try:
                if kind=="hotkey":
                    fn=self._hotkeys.get(arg)
                    if fn: fn()
                elif kind=="external":
                    self.handle_external(arg)
            except Exception: pass

    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg==WM_QUERYENDSESSION:
                self._save_state_now()
                return 1
            if msg==WM_ENDSESSION:
                if wp: self._save_state_now()
                return 0
            if msg==WM_POWERBROADCAST:
                if wp==PBT_APMSUSPEND:
                    self._save_state_now()
                    return 1
                return user32.CallWindowProcW(self._old_proc, hwnd, msg, wp, lp)
            if msg==WM_HOTKEY:
                if int(wp) in self._hotkeys:
                    self._win_events.put(("hotkey", int(wp)))
                    return 0
            if msg==WM_DROPFILES:
                buf=ctypes.create_unicode_buffer(1024)
                shell32.DragQueryFileW(wp, 0, buf, 1024); shell32.DragFinish(wp)
                self._win_events.put(("external", buf.value))
                return 0
            if msg==WM_COPYDATA:
                cds=ctypes.cast(lp, ctypes.POINTER(COPYDATASTRUCT)).contents
                if cds.lpData and cds.cbData>1:
                    s=ctypes.wstring_at(cds.lpData, cds.cbData//2).rstrip("\0")
                    self._win_events.put(("external", s))
                return 1
        except Exception:
            pass
        return user32.CallWindowProcW(self._old_proc, hwnd, msg, wp, lp)

    def handle_external(self, path):
        self.root.deiconify(); self.root.lift(); self.root.focus_force()
        if not path: return
        path=os.path.abspath(path)
        if os.path.isdir(path): self.load_book(path)
        elif os.path.isfile(path) and is_audio(path):
            self.load_book(os.path.dirname(path), path, autoplay=True)

    # ---------- дерево папок (синхронизировано с текущей книгой) ----------
    @staticmethod
    def _skip_dir(name):
        n=name.lower()
        return name.startswith(("$",".")) or n=="system volume information"

    @staticmethod
    def _skip_scan_dir(name):
        n=name.lower()
        return (name.startswith(("$",".")) or n in (
            "system volume information","windows","program files",
            "program files (x86)","programdata","recovery","perflogs","appdata"))

    def _tree_key(self, path):
        return os.path.normcase(os.path.normpath(path))

    def _tree_new_iid(self):
        self._tree_next_iid+=1
        return str(self._tree_next_iid)

    def _tree_iid_of(self, path):
        if not path: return ""
        return self._tree_iids.get(self._tree_key(path), "")

    def _tree_path_of(self, iid):
        return self._tree_paths.get(iid, "")

    def _tree_del_iid(self, iid):
        try:
            for c in self.tree.get_children(iid): self._tree_del_iid(c)
        except Exception: pass
        p=self._tree_paths.pop(iid, None)
        if p:
            k=self._tree_key(p)
            if self._tree_iids.get(k)==iid: self._tree_iids.pop(k, None)

    def _tree_delete_nodes(self, *iids):
        for iid in iids: self._tree_del_iid(iid)
        if iids: self.tree.delete(*iids)

    def _fill_drives(self):
        mask=kernel32.GetLogicalDrives()
        for i in range(26):
            if mask>>i&1:
                d=chr(65+i)+":\\"
                self._tree_add("", d, d)

    def _run_io_timeout(self, fn, default, timeout=0.6):
        q=queue.Queue()
        def worker():
            try: q.put(fn())
            except Exception: q.put(default)
        threading.Thread(target=worker, daemon=True).start()
        try: return q.get(timeout=timeout)
        except queue.Empty: return default

    def _has_subdirs(self, d):
        def scan():
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir() and not self._skip_dir(e.name): return True
                    except OSError: pass
            return False
        return self._run_io_timeout(scan, False)

    def _subdirs(self, d):
        def scan():
            out=[]
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir() and not self._skip_dir(e.name): out.append(e.path)
                    except OSError: pass
            return sorted(out, key=lambda p:natural_key(os.path.basename(p)))
        return self._run_io_timeout(scan, [])

    # --- фильтр «только папки с MP3» (фоновая проверка поддеревьев) ---
    MP3_SCAN_DEPTH=4

    def _tree_has_mp3(self, d, depth=None):
        if depth is None: depth=self.MP3_SCAN_DEPTH
        subs=[]
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_file(follow_symlinks=False):
                            if is_audio(e.name): return True
                        elif depth>0 and e.is_dir(follow_symlinks=False) and not self._skip_scan_dir(e.name):
                            subs.append(e.path)
                    except OSError: pass
        except Exception: pass
        if depth>0:
            for s in subs:
                if self._tree_has_mp3(s, depth-1): return True
        return False

    def _dir_has_mp3(self, d):
        key=os.path.normcase(os.path.normpath(d))
        if key in self._mp3_cache: return self._mp3_cache[key]
        found=self._tree_has_mp3(d)
        self._mp3_cache[key]=found
        return found

    def _tree_start_scan(self, node):
        if not node: return
        niid=self._tree_iid_of(node)
        if not niid or not self.tree.exists(niid): return
        gen=self._scan_gen; key=(node,gen)
        if key in self._scan_pending: return
        self._scan_pending.add(key)
        try:
            threading.Thread(target=self._tree_scan_worker, args=(node,gen), daemon=True).start()
        except Exception:
            self._scan_pending.discard(key)

    def _tree_scan_worker(self, node, gen):
        try:
            dirs=[s for s in self._subdirs(node) if self._dir_has_mp3(s)]
        except Exception:
            dirs=[]
        self._scan_q.put((node,gen,dirs))

    def _drain_scans(self):
        while True:
            try: node,gen,dirs=self._scan_q.get_nowait()
            except queue.Empty: break
            self._scan_pending.discard((node,gen))
            if gen!=self._scan_gen: continue
            self._apply_scan(node,dirs)

    def _apply_scan(self, node, dirs):
        niid=self._tree_iid_of(node)
        if not niid or not self.tree.exists(niid): return
        self._tree_syncing=True
        try:
            wanted={self._tree_key(d) for d in dirs}
            curkey=self._tree_key(self.folder) if self.folder else ""
            for c in list(self.tree.get_children(niid)):
                if self._is_placeholder(c):
                    self._tree_delete_nodes(c); continue
                p=self._tree_path_of(c)
                if not p:
                    self._tree_delete_nodes(c); continue
                ck=self._tree_key(p)
                if ck in wanted: continue
                if curkey and (curkey==ck or curkey.startswith(ck+os.sep)): continue
                self._tree_delete_nodes(c)
            for d in dirs: self._tree_add(node,d)
            for d in dirs:
                diid=self._tree_iid_of(d)
                if diid and self.tree.exists(diid) and self.tree.parent(diid)==niid:
                    self.tree.move(diid,niid,"end")
        except Exception:
            pass
        finally:
            self._tree_syncing=False

    def _invalidate_tree_scan(self):
        self._scan_gen+=1
        self._mp3_cache.clear()
        self._scan_pending.clear()
        try:
            while True: self._scan_q.get_nowait()
        except queue.Empty: pass

    def _rebuild_tree(self):
        self._tree_syncing=True
        try:
            self._tree_iids.clear(); self._tree_paths.clear()
            self.tree.delete(*self.tree.get_children(""))
        except Exception: pass
        finally:
            self._tree_syncing=False
        self._fill_drives()
        self._reveal(self.folder)

    def _on_mp3_filter_toggle(self):
        on=bool(self.mp3_only_var.get())
        self.data["settings"]["mp3_only"]=on
        self._invalidate_tree_scan()
        self._rebuild_tree()
        self.save()
        self.flash("Показаны только папки с аудио" if on else "Показаны все папки")

    def _is_placeholder(self, iid):
        try: v=self.tree.item(iid,"values")
        except Exception: return False
        return (not v) or v[0]==""

    def _tree_placeholder(self, parent):
        piid=self._tree_iid_of(parent) if parent else ""
        if parent and not piid: return
        iid=self._tree_new_iid()
        self.tree.insert(piid,"end",iid=iid,text="…",values=[""])
        self._tree_paths[iid]=""

    def _tree_add(self, parent, path, text=None):
        key=self._tree_key(path)
        old=self._tree_iids.get(key)
        if old and self.tree.exists(old): return path
        piid=self._tree_iid_of(parent) if parent else ""
        if parent and not piid: return path
        iid=self._tree_new_iid()
        self.tree.insert(piid,"end",iid=iid,
                         text=text if text is not None else (os.path.basename(path) or path),
                         values=[path])
        self._tree_iids[key]=iid; self._tree_paths[iid]=path
        if self._has_subdirs(path): self._tree_placeholder(path)
        return path

    def _tree_find(self, parent, path):
        key=self._tree_key(path)
        piid=self._tree_iid_of(parent) if parent else ""
        if parent and not piid: return ""
        for c in self.tree.get_children(piid):
            p=self._tree_path_of(c)
            if p and self._tree_key(p)==key: return p
        return ""

    def _tree_populate(self, node):
        niid=self._tree_iid_of(node) if node else ""
        if not niid or not self.tree.exists(niid): return
        ch=self.tree.get_children(niid)
        if len(ch)!=1 or not self._is_placeholder(ch[0]): return
        if self.mp3_only_var.get():
            self._tree_start_scan(node)
            return
        self._tree_delete_nodes(ch[0])
        for s in self._subdirs(node): self._tree_add(node,s)

    def _tree_locate(self, path):
        try:
            path=os.path.abspath(path)
            drive,tail=os.path.splitdrive(path)
            if not drive: return ""
            root=drive+os.sep; cur=""
            for iid in self.tree.get_children(""):
                p=self._tree_path_of(iid)
                if p and self._tree_key(p)==self._tree_key(root): cur=p; break
            if not cur: return ""
            for part in [p for p in tail.split(os.sep) if p]:
                self._tree_populate(cur)
                found=self._tree_find(cur,os.path.join(cur,part))
                if not found: return ""
                cur=found
            return cur
        except Exception:
            return ""

    def _tree_open(self, _):
        path=self._tree_path_of(self.tree.focus())
        if path: self._tree_populate(path)

    def _tree_select(self, _):
        if self._tree_syncing: return
        sel=self.tree.selection(); iid=sel[0] if sel else self.tree.focus()
        if not iid or not self.tree.exists(iid): return
        d=self._tree_path_of(iid)
        cur=self._tree_key(self.folder) if self.folder else ""
        if d and os.path.isdir(d) and self._tree_key(d)!=cur:
            self.load_book(d)

    def _reveal(self, path):
        if not path or not self.sync_tree_var.get(): return
        try:
            path=os.path.abspath(path)
            drive,tail=os.path.splitdrive(path)
            if not drive: return
            root=drive+os.sep; cur=""
            for iid in self.tree.get_children(""):
                p=self._tree_path_of(iid)
                if p and self._tree_key(p)==self._tree_key(root): cur=p; break
            if not cur: return
            self._tree_syncing=True
            parts=[p for p in tail.split(os.sep) if p]
            for i,part in enumerate(parts):
                self._tree_populate(cur)
                nxt=os.path.join(cur,part)
                found=self._tree_find(cur,nxt) or self._tree_add(cur,nxt,part)
                cur=found
                if i<len(parts)-1:
                    ciid=self._tree_iid_of(cur)
                    if ciid: self.tree.item(ciid,open=True)
            ciid=self._tree_iid_of(cur)
            if not ciid: return
            self.tree.item(ciid,open=True)
            self._tree_populate(cur)
            for old in self.tree.tag_has("cur"):
                if old!=ciid:
                    self.tree.item(old,tags=tuple(t for t in self.tree.item(old,"tags") if t!="cur"))
            self.tree.item(ciid,tags=("cur",))
            self.tree.selection_set(ciid); self.tree.focus(ciid); self.tree.see(ciid)
        except Exception:
            pass
        finally:
            self._tree_syncing=False

    def _tree_rescan(self, path):
        node=self._tree_locate(path) if path else ""
        niid=self._tree_iid_of(node) if node else ""
        if not niid or not self.tree.exists(niid): return
        self._tree_syncing=True
        try:
            ch=self.tree.get_children(niid)
            if self.mp3_only_var.get():
                if ch or self._has_subdirs(node):
                    self._tree_delete_nodes(*ch)
                    if self._has_subdirs(node):
                        self._tree_placeholder(node)
                        self._tree_start_scan(node)
            elif ch or self._has_subdirs(node):
                self._tree_delete_nodes(*ch)
                for s in self._subdirs(node): self._tree_add(node,s)
        except Exception:
            pass
        finally:
            self._tree_syncing=False

    def _tree_refresh(self, path=None):
        path=path or self.folder
        if not path: return
        self._invalidate_tree_scan()
        if self.folder and os.path.normcase(os.path.normpath(path))==os.path.normcase(os.path.normpath(self.folder)):
            self.load_book(self.folder)
        else:
            self._tree_rescan(path); self._reveal(self.folder)
        self.flash("Дерево обновлено")

    def _tree_collapse(self):
        self._tree_syncing=True
        try:
            for iid in self.tree.get_children(""): self.tree.item(iid,open=False)
        finally:
            self._tree_syncing=False
        self._reveal(self.folder)

    def _on_sync_toggle(self):
        on=bool(self.sync_tree_var.get())
        self.data["settings"]["sync_tree"]=on
        self.sync_lbl.configure(text="синхронно" if on else "выкл.")
        if on and self.folder: self._reveal(self.folder)
        self.save()
        self.flash("Дерево следует за книгой" if on else "Дерево отвязано от книги")

    def _tree_menu(self, e):
        iid=self.tree.identify_row(e.y)
        if not iid: return
        self._tree_syncing=True
        try: self.tree.selection_set(iid); self.tree.focus(iid)
        finally: self._tree_syncing=False
        path=self._tree_path_of(iid)
        m=tk.Menu(self.root, tearoff=0, bg=PAPER, fg=INK, activebackground=SEL)
        if path and os.path.isdir(path):
            m.add_command(label="Открыть папку", command=lambda p=path:self.load_book(p))
        m.add_command(label="Обновить дерево", command=lambda p=path:self._tree_refresh(p))
        if path and os.path.isdir(path):
            m.add_command(label="Показать в проводнике", command=lambda p=path:os.startfile(p))
        m.add_separator()
        m.add_command(label="Свернуть всё (кроме текущей)", command=self._tree_collapse)
        m.tk_popup(e.x_root,e.y_root)

    # ---------- книга ----------
    def load_book(self, folder, file=None, autoplay=False):
        if not folder or not self._run_io_timeout(lambda: os.path.isdir(folder), False):
            self.flash("Папка недоступна")
            return
        if self.folder and self.index>=0: self.save_pos()
        mci("close tb"); self.state="stopped"
        self.folder=os.path.abspath(folder)
        names=self._run_io_timeout(lambda: [f for f in os.listdir(folder) if is_audio(f)], None, timeout=1.5)
        if names is None:
            self.flash("Папка не отвечает (таймаут сети)"); return
        names.sort(key=natural_key)
        self.files=[os.path.join(folder,n) for n in names]
        self.bad=set()
        self.durs=[mp3_duration(p) if p.lower().endswith(".mp3") else 0 for p in self.files]
        self.chapters.delete(*self.chapters.get_children())
        for i,p in enumerate(self.files):
            self.chapters.insert("","end",iid=str(i),
                values=(i+1, os.path.splitext(os.path.basename(p))[0], fmt(self.durs[i]) if self.durs[i] else "--:--"))
        b=self.data["books"].get(self._book_key(self.folder),{})
        self.index=0; self.pos=0
        saved_file=(b.get("file") or "").lower()
        wanted=os.path.basename(file).lower() if file else saved_file
        if wanted:
            for i,p in enumerate(self.files):
                if os.path.basename(p).lower()==wanted:
                    self.index=i
                    self.pos=self._stored_pos(b, os.path.basename(p))
                    break
        if self.files:
            self._open_track(self.index, self.pos, play=autoplay)
            key=self._normkey(self.folder)
            recent=[self.folder]
            for p in self.data["recent"]:
                try:
                    if self._normkey(p)!=key: recent.append(p)
                except Exception: pass
            self.data["recent"]=recent[:12]
            self.data["settings"]["last"]=self.folder
            recent_docs(self.folder)
        else:
            self.index=-1; self.length=0
            self.flash("В папке нет аудиофайлов")
        self._rebuild_recent()
        self._refresh_marks(); self._update_info(); self._draw_bar()
        self._tree_rescan(self.folder)
        self._reveal(self.folder); self.save()

    def _open_track(self, i, pos=0, play=False):
        if i<0 or i>=len(self.files): return False
        start=-1; failed=[]
        for j in range(i, len(self.files)):
            mci("close tb")
            p=self.files[j]; ext=os.path.splitext(p)[1].lower()
            typ="waveaudio" if ext==".wav" else "mpegvideo"
            e=mci('open "%s" type %s alias tb'%(p,typ))
            if e:
                failed.append((os.path.basename(p), e))
                self.bad.add(j)
                continue
            self.bad.discard(j)
            start=j; break
        if start<0:
            name,e=failed[-1] if failed else ("",0)
            self.flash("Не открыть: %s"%mci_err(e)); self.state="stopped"
            self.b_play.configure(text="▶")
            self._refresh_marks()
            return False
        if failed:
            self.flash("Пропущен неоткрывшийся файл: %s"%failed[0][0])
        self.index=start; self.pos=max(0, pos if start==i else 0)
        mci("setaudio tb volume to %d"%(int(self.vol.get())*10))
        L=mci_q("status tb length")
        self._mci_len=int(L) if L.isdigit() else 0
        self.length=self.durs[start] or self._mci_len
        if self.length and self.pos>=self.length-800: self.pos=0
        if play:
            mci("play tb from %d"%self._to_mci(self.pos)); self.state="playing"
        else:
            if self.pos:
                mci("seek tb to %d"%self._to_mci(self.pos))
                q=self._from_mci(mci_q("status tb position"))
                if q is None or abs(q-self.pos)>1500:
                    mci("play tb from %d"%self._to_mci(self.pos)); mci("pause tb")
            self.state="paused"
        if self.length and not self.durs[start]:
            self.durs[start]=self.length
            self.chapters.set(str(start),"dur",fmt(self.length))
        self._refresh_marks(); self._update_time(); self._update_info()
        self.b_play.configure(text="⏸" if self.state=="playing" else "▶")
        return True

    def _refresh_marks(self):
        bad=getattr(self,"bad",set())
        for i in range(len(self.files)):
            if i==self.index: tags=("cur",)
            elif i in bad: tags=("bad",)
            elif i<self.index: tags=("done",)
            else: tags=()
            self.chapters.item(str(i),tags=tags)
        if self.index>=0:
            self.chapters.selection_set(str(self.index)); self.chapters.see(str(self.index))

    def _from_mci(self, p):
        if not p.isdigit(): return None
        p=int(p)
        if self.length>0 and self._mci_len>0 and abs(self.length-self._mci_len)>2000:
            return min(self.length, int(p*self.length/self._mci_len))
        return p

    def _to_mci(self, ms):
        if self.length>0 and self._mci_len>0 and abs(self.length-self._mci_len)>2000:
            return int(ms*self._mci_len/self.length)
        return ms

    # ---------- транспорт ----------
    def play_pause(self):
        if not self.files: return
        if self.state=="playing":
            mci("pause tb"); self.state="paused"; self.save_pos()
        elif self.state=="paused":
            p=self._from_mci(mci_q("status tb position"))
            pos=p if p is not None else self.pos
            if self.length and pos>=self.length-800: pos=0
            mci("play tb from %d"%self._to_mci(pos)); self.state="playing"
        else:
            self._open_track(self.index if self.index>=0 else 0, self.pos, play=True)
        self.b_play.configure(text="⏸" if self.state=="playing" else "▶")
        self._update_time()

    def _play_index(self, i, pos=None, play=True):
        if i<0 or i>=len(self.files): return
        if self.index>=0: self.save_pos()
        if pos is None:
            b=self.data["books"].get(self._book_key(self.folder),{}) if self.folder else {}
            pos=self._stored_pos(b, os.path.basename(self.files[i]))
        self._open_track(i, pos, play=play)
        self.save_pos()

    def _chapter_dclick(self, e):
        if self.chapters.identify_region(e.x,e.y)!="cell": return
        row=self.chapters.identify_row(e.y)
        if not row: return
        self.chapters.selection_set(row); self.chapters.focus(row)
        self.play_selected()

    def play_selected(self, resume=True):
        s=self.chapters.selection()
        if not s: return
        i=int(s[0])
        if resume and i==self.index:
            if self.state!="playing": self.play_pause()
            return
        self._play_index(i, None if resume else 0)

    def play_selected_from_start(self):
        s=self.chapters.selection()
        if not s: return
        self._play_index(int(s[0]), 0)

    def stop(self):
        if self.state=="playing":
            p=self._from_mci(mci_q("status tb position"))
            if p is not None: self.pos=p
        mci("close tb"); self.state="stopped"
        self.b_play.configure(text="▶"); self._update_time(); self.save_pos()

    def prev(self):
        if self.index>0:
            self._play_index(self.index-1, play=(self.state=="playing"))

    def next(self):
        if self.index+1<len(self.files):
            self._play_index(self.index+1, play=(self.state=="playing"))
        else:
            self.stop()

    def seek(self, ms):
        if not self.files or self.index<0: return
        ms=max(0, min(ms, self.length or ms))
        if self.state=="playing":
            mci("play tb from %d"%self._to_mci(ms))
        elif self.state=="paused":
            mci("seek tb to %d"%self._to_mci(ms))
            p=self._from_mci(mci_q("status tb position"))
            if p is None or abs(p-ms)>1500:
                mci("play tb from %d"%self._to_mci(ms)); mci("pause tb")
        self.pos=ms; self._update_time(); self.save_pos()

    def _vol_change(self, _):
        v=int(self.vol.get()); self.vol_lbl.configure(text="%d%%"%v)
        if self.state!="stopped": mci("setaudio tb volume to %d"%(v*10))
        self.data["settings"]["volume"]=v

    def _tick(self):
        try:
            self._drain_win_events()
            self._drain_scans()
            if self.state=="playing":
                mode=mci_q("status tb mode")
                if mode=="stopped":
                    if self.index+1<len(self.files):
                        self.pos=self.length; self.save_pos()
                        b=self.data["books"].get(self._book_key(self.folder),{})
                        pos=self._stored_pos(b, os.path.basename(self.files[self.index+1]))
                        self._open_track(self.index+1, pos, play=True)
                    else:
                        self.state="stopped"; self.pos=self.length
                        self.b_play.configure(text="▶"); self.flash("Книга дочитана")
                    self.save_pos()
                else:
                    p=self._from_mci(mci_q("status tb position"))
                    if p is not None: self.pos=p
                    if not self._drag: self._update_time()
        except Exception:
            pass
        finally:
            try: self.root.after(250, self._tick)
            except Exception: pass

    # ---------- полоса ----------
    def _bar_ms(self, x):
        w=max(1,self.bar.winfo_width())
        return int((x/w)*self.length) if self.length else 0

    def _bar_press(self, e):
        if self.index<0 or not self.length: return
        self._drag=True; self._draw_bar(self._bar_ms(e.x))

    def _bar_motion(self, e):
        if self._drag: self._draw_bar(self._bar_ms(e.x))

    def _bar_release(self, e):
        if self._drag:
            self._drag=False; self.seek(self._bar_ms(e.x))

    def _bar_wheel(self, e):
        self.seek(self.pos+(5000 if e.delta>0 else -5000))

    def _draw_bar(self, preview=None):
        c=self.bar; c.delete("all")
        w=c.winfo_width(); h=c.winfo_height()
        if w<=1 or h<=1: return
        pos=self.pos if preview is None else preview
        if self.length>0:
            fw=int(w*min(1.0, max(0,pos)/self.length))
            if fw>0: c.create_rectangle(0,0,fw,h,fill=ACCENT,width=0)
        txt=c.create_text(w//2, h//2, text="%s / %s"%(fmt(pos),fmt(self.length)),
                          fill=INK, font=("Consolas",10,"bold"))
        bb=c.bbox(txt)
        if bb:
            x0,y0,x1,y1=bb
            rect=c.create_rectangle(x0-6,y0-1,x1+6,y1+1,fill=BAR_BG,outline="",width=0)
            c.tag_lower(rect,txt)

    def _update_time(self):
        self._draw_bar()

    def _update_info(self):
        if not self.files:
            self.info.configure(text="Файл → Открыть папку…"); return
        total=sum(self.durs)
        self.info.configure(text="%s   ·   глав: %d   ·   книга: %s   ·   глава %d/%d"%(
            os.path.basename(self.folder), len(self.files), fmt(total), self.index+1, len(self.files)))

    def flash(self, t):
        if self._flash_job:
            try: self.root.after_cancel(self._flash_job)
            except Exception: pass
            self._flash_job=None
        self.msg.configure(text=t)
        def clear():
            self._flash_job=None
            try: self.msg.configure(text="")
            except Exception: pass
        self._flash_job=self.root.after(3500, clear)

    # ---------- файлы ----------
    def _chapter_menu(self, e):
        r=self.chapters.identify_row(e.y)
        if r: self.chapters.selection_set(r)
        m=tk.Menu(self.root, tearoff=0, bg=PAPER, fg=INK, activebackground=SEL)
        m.add_command(label="Играть / продолжить", command=self.play_selected)
        m.add_command(label="Играть с начала", command=self.play_selected_from_start)
        m.add_command(label="Удалить в корзину\tDel", command=self.delete_selected)
        m.add_command(label="Показать в проводнике", command=self.show_explorer)
        m.tk_popup(e.x_root,e.y_root)

    def delete_selected(self):
        s=self.chapters.selection()
        if not s: return
        i=int(s[0]); p=self.files[i]
        if not recycle(p):
            self.flash("Не удалось удалить"); return
        was_current=(i==self.index); was_playing=(self.state=="playing")
        if was_current: mci("close tb"); self.state="stopped"
        self.files.pop(i); self.durs.pop(i)
        if hasattr(self,"bad"):
            self.bad={(k-1 if k>i else k) for k in self.bad if k!=i}
        self.chapters.delete(*self.chapters.get_children())
        for j,q in enumerate(self.files):
            self.chapters.insert("","end",iid=str(j),
                values=(j+1, os.path.splitext(os.path.basename(q))[0], fmt(self.durs[j]) if self.durs[j] else "--:--"))
        if was_current:
            if self.files:
                self.index=min(i,len(self.files)-1)
                self._open_track(self.index,0,play=was_playing)
            else:
                self.index=-1; self.length=0; self.pos=0
        elif i<self.index: self.index-=1
        self._refresh_marks(); self._update_info(); self._draw_bar(); self.save_pos()
        self.flash("Удалено в корзину")

    def show_explorer(self):
        if not self.folder: return
        if self.index>=0 and self.files:
            subprocess.Popen(['explorer','/select,',self.files[self.index]])
        else:
            os.startfile(self.folder)

    # ---------- диалоги / база / ассоциации ----------
    def open_folder(self):
        d=filedialog.askdirectory(initialdir=self.folder or program_dir())
        if d: self.load_book(os.path.normpath(d))

    def open_file(self):
        p=filedialog.askopenfilename(initialdir=self.folder or program_dir(),
            filetypes=[("Аудио","*.mp3 *.wav *.wma"),("Все файлы","*.*")])
        if p: self.load_book(os.path.dirname(p), p, autoplay=True)

    def export_db(self):
        self.save_pos()
        name="backup-%s.json"%datetime.now().strftime("%Y%m%d-%H%M%S")
        dst=os.path.join(self.dir,name)
        try:
            with open(dst,"w",encoding="utf-8") as f: json.dump(self.data,f,ensure_ascii=False,indent=1)
            messagebox.showinfo("Экспорт","База сохранена:\n"+dst)
        except Exception as e:
            messagebox.showerror("Экспорт","Не удалось: %s"%e)

    def import_db(self):
        p=filedialog.askopenfilename(initialdir=self.dir, filetypes=[("JSON","*.json")])
        if not p: return
        try:
            with open(p,encoding="utf-8") as f: d=json.load(f)
            assert "books" in d
        except Exception as e:
            messagebox.showerror("Импорт","Файл не похож на базу: %s"%e); return
        if not messagebox.askyesno("Импорт","Заменить текущие позиции данными из файла?"):
            return
        for b in d["books"].values():
            if isinstance(b,dict):
                b.pop("bookmarks",None)
                b.pop("positions",None)
        self.data["books"]=d["books"]
        self.data["recent"]=self._clean_recent(self.data["recent"]+list(d.get("recent",[])))
        self.save(); self._rebuild_recent()
        if self.folder: self.load_book(self.folder)
        self.flash("База импортирована")

    def _exe_cmd(self):
        if getattr(sys,"frozen",False):
            return '"%s" "%%1"'%sys.executable, os.path.basename(sys.executable)
        pyw=sys.executable.replace("python.exe","pythonw.exe")
        if not os.path.exists(pyw): pyw=sys.executable
        return '"%s" "%s" "%%1"'%(pyw, os.path.abspath(__file__)), os.path.basename(pyw)

    def _set_window_icon(self, win):
        ico=icon_file()
        if ico:
            try: win.iconbitmap(ico)
            except Exception: pass

    def _assoc_cmd_icon(self):
        cmd,_=self._exe_cmd()
        if getattr(sys,"frozen",False):
            # Скомпилированный exe: иконка уже встроена в него флагом --icon,
            # поэтому отдельный .ico рядом с exe для ассоциаций не нужен.
            icon='"%s",0'%sys.executable
        else:
            ico=stable_icon_file()
            icon=('"%s",0'%ico) if ico else ('"%s",0'%sys.executable)
        return cmd, icon

    def _reg_set(self, subkey, value, data, typ=winreg.REG_SZ):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as k:
            winreg.SetValueEx(k, value, 0, typ, data)

    def _reg_delete_tree(self, subkey):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as k:
                children=[]; i=0
                while True:
                    try: children.append(winreg.EnumKey(k, i)); i+=1
                    except OSError: break
        except FileNotFoundError:
            return
        except Exception:
            children=[]
        for ch in children:
            self._reg_delete_tree(subkey+"\\"+ch)
        try: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
        except Exception: pass

    def _sync_assoc_menus(self):
        # Перед каждым открытием подменю сверяем галочку с фактическим состоянием
        # (UserChoice), чтобы она не расходилась с реальностью.
        try: self.assoc_var.set(self._assoc_is_default())
        except Exception: pass

    def _assoc_is_default(self):
        return all(self._current_user_choice(e)==PROGID for e in AUDIO)

    def _clear_our_fallback(self, ext):
        # Если в HKCU\Software\Classes\<ext> по умолчанию записан наш ProgID,
        # Windows продолжит открывать файлы нами даже без UserChoice — убираем.
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\%s"%ext,
                                0, winreg.KEY_QUERY_VALUE|winreg.KEY_SET_VALUE) as k:
                try: val=winreg.QueryValueEx(k, "")[0]
                except OSError: val=""
                if isinstance(val,str) and val.strip().lower()==PROGID.lower():
                    try: winreg.DeleteValue(k, "")
                    except OSError: winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "")
        except OSError: pass
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\ApplicationAssociationToasts",
                0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, PROGID+"_"+ext)
        except OSError: pass

    def _clear_user_choice(self, ext):
        path=r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\%s\UserChoice"%ext
        self._reg_delete_tree(path)
        self._reg_delete_tree(path+"Latest")
        self._clear_our_fallback(ext)

    def _reg_del_value(self, subkey, value):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, value)
        except OSError: pass

    def _unregister_app(self):
        # Полностью отвязываем программу от аудиофайлов: без UserChoice, без записи
        # по умолчанию в Software\Classes\<ext> и без нашего ProgID в OpenWithProgids,
        # чтобы Windows не открывала файлы нами «по инерции».
        for e in AUDIO:
            # Чужой выбор пользователя (другая программа) не трогаем.
            if self._current_user_choice(e)==PROGID:
                self._clear_user_choice(e)
            else:
                self._clear_our_fallback(e)
            self._reg_del_value(r"Software\Classes\%s\OpenWithProgids"%e, PROGID)
            self._reg_del_value(r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\%s\OpenWithProgids"%e, PROGID)
        self._reg_del_value(r"Software\RegisteredApplications", APP_REG_NAME)
        self._reg_delete_tree(r"Software\Classes\AudiobookPlayer")
        self._reg_delete_tree(r"Software\Classes\%s"%PROGID)
        sh_assoc_changed()

    def _on_assoc_toggle(self):
        want=bool(self.assoc_var.get())
        try:
            if want:
                cmd,icon=self._assoc_cmd_icon()
                self._register_app(cmd, icon)
                sid=current_user_sid()
                if not sid: raise RuntimeError("не удалось определить SID пользователя")
                for e in AUDIO: self._set_user_choice(e, PROGID, sid)
            else:
                self._unregister_app()
            sh_assoc_changed()
            ok=self._assoc_is_default()
            if ok!=want:
                raise RuntimeError("Windows не приняла изменение ассоциации")
            self.assoc_var.set(ok)
            self.flash("Ассоциация включена" if ok else "Ассоциация снята")
        except Exception as e:
            self.assoc_var.set(self._assoc_is_default())
            messagebox.showerror("Ассоциация","Не удалось: %s"%e)

    def _register_app(self, cmd, icon):
        pid=PROGID
        self._reg_set(r"Software\Classes\%s"%pid, "", TITLE)
        self._reg_set(r"Software\Classes\%s\DefaultIcon"%pid, "", icon)
        self._reg_set(r"Software\Classes\%s\Application"%pid, "ApplicationName", TITLE)
        self._reg_set(r"Software\Classes\%s\Application"%pid, "ApplicationIcon", icon)
        self._reg_set(r"Software\Classes\%s\shell\open"%pid, "", "Открыть")
        self._reg_set(r"Software\Classes\%s\shell\open\command"%pid, "", cmd)
        for e in AUDIO:
            try:
                self._reg_set(r"Software\Classes\%s\OpenWithProgids"%e, pid, b"", winreg.REG_NONE)
            except Exception:
                self._reg_set(r"Software\Classes\%s\OpenWithProgids"%e, pid, "", winreg.REG_SZ)
        cap=r"Software\Classes\AudiobookPlayer\Capabilities"
        self._reg_set(cap, "ApplicationName", TITLE)
        self._reg_set(cap, "ApplicationDescription", "Плеер аудиокниг")
        self._reg_set(cap, "ApplicationIcon", icon)
        for e in AUDIO:
            self._reg_set(cap+r"\FileAssociations", e, pid)
        self._reg_set(r"Software\RegisteredApplications", APP_REG_NAME,
                      r"Software\Classes\AudiobookPlayer\Capabilities")

    def _current_user_choice(self, ext):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\%s\UserChoice"%ext) as k:
                return winreg.QueryValueEx(k, "ProgId")[0]
        except Exception:
            return ""

    def _set_user_choice(self, ext, pid, sid):
        path=r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\%s\UserChoice"%ext
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\ApplicationAssociationToasts") as k:
                winreg.SetValueEx(k, pid+"_"+ext, 0, winreg.REG_DWORD, 0)
        except Exception:
            pass
        # Windows проверяет хеш по времени последней записи ключа (с точностью
        # до минуты), поэтому если запись попала на границу минуты — повторяем.
        for _ in range(3):
            when=datetime.now().replace(second=0, microsecond=0)
            hv=userchoice_hash(ext, sid, pid, when=when)
            if not hv: raise RuntimeError("пустой хеш")
            try: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except FileNotFoundError: pass
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
                winreg.SetValueEx(k, "Hash", 0, winreg.REG_SZ, hv)
                winreg.SetValueEx(k, "ProgId", 0, winreg.REG_SZ, pid)
            if datetime.now().replace(second=0, microsecond=0)==when:
                return

    def help_keys(self):
        w=tk.Toplevel(self.root); w.title("Горячие клавиши"); w.configure(bg=PAPER)
        self._set_window_icon(w)
        w.geometry("430x350"); w.transient(self.root)
        t=tk.Text(w, bg=PAPER, fg=INK, font=("Consolas",10), bd=0, padx=16, pady=12)
        t.pack(fill="both", expand=True)
        t.insert("1.0",
    "Пробел      пауза / продолжить\n"
    "Enter       играть выбранную главу\n"
    "↑ / ↓       выбор главы в списке\n"
    "Двойной клик — играть / продолжить с места\n"
    "Один клик — только выбрать главу\n"
    "Правая кнопка — «Играть с начала» и др.\n"
    "Del         выбранный файл → в корзину\n"
    "F5          обновить папку\n"
    "Ctrl+O      открыть папку\n"
    "Esc         стоп\n"
    "Ctrl+колесо  размер шрифта дерева и списка глав\n"
    "Медиа-клавиши — пауза/play, стоп, следующая/предыдущая\n\n"
    "Мышь: клик/перетаскивание по полосе — перемотка,\n"
    "колесо над полосой — ±5 секунд.\n"
    "Правая кнопка на главе — меню.")
        t.configure(state="disabled")

    # ---------- клавиши / закрытие ----------
    def _bind_keys(self):
        def guard(fn):
            def h(e):
                w=self.root.focus_get()
                if isinstance(w,(tk.Entry,tk.Text,ttk.Entry,tk.Button,ttk.Button,
                                 tk.Checkbutton,ttk.Checkbutton,tk.Radiobutton,ttk.Radiobutton)):
                    return
                fn(); return "break"
            return h
        self.root.bind_all("<Control-MouseWheel>", self._wheel_font)
        self.tree.bind("<Control-MouseWheel>", self._wheel_font)
        self.chapters.bind("<Control-MouseWheel>", self._wheel_font)
        self.root.bind_all("<space>", guard(self.play_pause))
        self.root.bind_all("<Escape>", guard(self.stop))
        self.root.bind_all("<F5>", guard(self._tree_refresh))
        self.root.bind_all("<Control-o>", guard(self.open_folder))
        self.root.bind_all("<Control-O>", guard(self.open_folder))
        self.root.bind_all("<Delete>", guard(self.delete_selected))
        self.root.bind_all("<Return>", guard(self._enter))

    def _enter(self):
        self.play_selected()

    def _on_close(self):
        if self.folder and self.index>=0: self.save_pos()
        else: self.save()
        self._unregister_hotkeys()
        mci("close tb")
        self.root.destroy()

    def run(self): self.root.mainloop()

# ================= вход =================

_MUTEX_HANDLE = None

def main():
    global _MUTEX_HANDLE
    arg=None
    if len(sys.argv)>1:
        a=sys.argv[1]
        if os.path.isdir(a) or os.path.isfile(a): arg=os.path.abspath(a)
    _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, MUTEX)
    if kernel32.GetLastError()==183:          # уже запущен — переслать путь и выйти
        # Не запускаем второй экземпляр: если первый не ответил, показываем сообщение.
        if not send_to_existing(arg or ""):
            notify_existing_timeout()
        return
    App(arg).run()

if __name__=="__main__":
    main()