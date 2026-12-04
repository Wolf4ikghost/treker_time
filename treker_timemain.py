"""
Трекер времени — по мотивам Duolingo.
 
• Обзор:      время в приложении сегодня, дневная цель, серия дней, график за 7 дней.
• Программы:  какая программа открыта сейчас (с иконкой) и сколько времени
              за день проведено в каждой. Сам трекер не учитывается.
• Настройки:  цель, пауза при бездействии, тема (светлая / тёмная).
 
Навигация — узкая вертикальная панель слева (только иконки).
Кнопка ☰ внизу панели раскрывает её поверх окна с подписями.
 
Работает на Windows без сторонних библиотек.
(На Linux нужен xdotool (+ xprintidle для простоя), на macOS — osascript;
 там вместо иконок программ рисуется цветной кружок с буквой.)
 
Данные: ~/.duo_time_tracker.json   Ошибки (если будут): ~/.duo_time_tracker.log
Запуск:  pythonw time_tracker.py   (без окна консоли)
"""
 
import base64
import json
import math
import os
import struct
import subprocess
import sys
import time
import traceback
import tkinter as tk
import tkinter.font as tkfont
import zlib
from datetime import date, timedelta
from pathlib import Path
 
DATA_FILE = Path.home() / ".duo_time_tracker.json"
LOG_FILE = Path.home() / ".duo_time_tracker.log"
 
FONT = "Segoe UI" if sys.platform == "win32" else "Helvetica"
 
GREEN = "#58CC02"
GREEN_DARK = "#46A302"
ORANGE = "#FF9600"
ORANGE_LIGHT = "#FFC800"
BLUE = "#1CB0F6"
PALETTE = ["#58CC02", "#1CB0F6", "#FF9600", "#CE82FF", "#FF4B4B", "#FFC800", "#2B70C9", "#00CD9C"]
 
THEMES = {
    "light": {"bg": "#F3F5F7", "card": "#FFFFFF", "sidebar": "#FFFFFF", "border": "#E4E8EB",
              "text": "#2B2F33", "muted": "#98A2AA", "track": "#E8ECEF", "hover": "#F1F3F5",
              "active": "#E9F8DC", "partial": "#BDE89A", "shine": "#8EE32A"},
    "dark":  {"bg": "#0F1A1F", "card": "#1A262C", "sidebar": "#152128", "border": "#26343C",
              "text": "#EEF3F6", "muted": "#7F929C", "track": "#2A3942", "hover": "#22313A",
              "active": "#1E3519", "partial": "#3D6A1E", "shine": "#79C428"},
}
 
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_FULL = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря"]
 
SELF_NAME = "Трекер времени (это окно)"   # сам трекер — в список не попадает
MIN_SHOW_SECONDS = 1                      # программы, где были меньше секунды, скрываются
 
SIDEBAR_COLLAPSED = 68
SIDEBAR_EXPANDED = 210
PAGES = [("overview", "Обзор"), ("apps", "Программы"), ("settings", "Настройки")]
 
 
def log_error():
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S]\n") + traceback.format_exc() + "\n")
    except Exception:
        pass
 
 
# ====================================================================
#  PNG-кодировщик (иконки в tkinter без Pillow)
# ====================================================================
 
def rgba_to_png(w, h, rgba):
    raw = b"".join(b"\x00" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
 
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
 
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))
 
 
# ====================================================================
#  Определение активной программы
# ====================================================================
 
class ActiveWindowDetector:
    """active() -> {'pid', 'name', 'title', 'path'};  idle_seconds();  icon_rgba(path, size)."""
 
    def __init__(self):
        self._names = {}
        self.win = False
        if sys.platform == "win32":
            try:
                self._init_windows()
                self.win = True
            except Exception:
                log_error()
 
    # ---------- Windows ----------
    def _init_windows(self):
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        u = self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        k = self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        v = self.version = ctypes.WinDLL("version", use_last_error=True)
        s = self.shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        g = self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
 
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetWindowTextLengthW.argtypes = [wt.HWND]
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        k.OpenProcess.restype = wt.HANDLE
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]
        v.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        v.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        v.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR,
                                     ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT)]
 
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]
 
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                        ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]
 
        class SHFILEINFOW(ctypes.Structure):
            _fields_ = [("hIcon", wt.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wt.DWORD),
                        ("szDisplayName", wt.WCHAR * 260), ("szTypeName", wt.WCHAR * 80)]
 
        self.LASTINPUTINFO, self.BMIH, self.SHFILEINFOW = LASTINPUTINFO, BITMAPINFOHEADER, SHFILEINFOW
 
        # --- иконки ---
        u.PrivateExtractIconsW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(wt.HICON), ctypes.POINTER(wt.UINT), wt.UINT, wt.UINT]
        u.PrivateExtractIconsW.restype = wt.UINT
        s.ExtractIconExW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.HICON),
                                     ctypes.POINTER(wt.HICON), wt.UINT]
        s.ExtractIconExW.restype = wt.UINT
        s.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.c_void_p, wt.UINT, wt.UINT]
        s.SHGetFileInfoW.restype = ctypes.c_size_t
        u.DestroyIcon.argtypes = [wt.HICON]
        u.DrawIconEx.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, wt.HICON, ctypes.c_int, ctypes.c_int,
                                 wt.UINT, wt.HBRUSH, wt.UINT]
        u.GetDC.argtypes = [wt.HWND]
        u.GetDC.restype = wt.HDC
        u.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        g.CreateCompatibleDC.argtypes = [wt.HDC]
        g.CreateCompatibleDC.restype = wt.HDC
        g.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                       wt.HANDLE, wt.DWORD]
        g.CreateDIBSection.restype = wt.HBITMAP
        g.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        g.SelectObject.restype = wt.HGDIOBJ
        g.DeleteObject.argtypes = [wt.HGDIOBJ]
        g.DeleteDC.argtypes = [wt.HDC]
 
    def _win_description(self, path):
        """«Описание файла» из exe: chrome.exe -> Google Chrome."""
        ct, wt = self.ct, self.wt
        try:
            size = self.version.GetFileVersionInfoSizeW(path, None)
            if not size:
                return None
            buf = ct.create_string_buffer(size)
            if not self.version.GetFileVersionInfoW(path, 0, size, buf):
                return None
            ptr, ln = ct.c_void_p(), wt.UINT()
            langs = []
            if self.version.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ct.byref(ptr), ct.byref(ln)) \
                    and ln.value >= 4:
                arr = ct.cast(ptr, ct.POINTER(wt.WORD))
                langs.append((arr[0], arr[1]))
            langs += [(0x0409, 0x04B0), (0x0419, 0x04B0), (0x0409, 0x04E4)]
            for lang, cp in langs:
                key = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
                if self.version.VerQueryValueW(buf, key, ct.byref(ptr), ct.byref(ln)) and ln.value > 1:
                    text = ct.wstring_at(ptr.value).strip()
                    if text:
                        return text
        except Exception:
            log_error()
        return None
 
    def _win_active(self):
        ct, wt = self.ct, self.wt
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wt.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        length = self.user32.GetWindowTextLengthW(hwnd)
        tbuf = ct.create_unicode_buffer(length + 1)
        self.user32.GetWindowTextW(hwnd, tbuf, length + 1)
        title = tbuf.value
 
        path = ""
        h = self.kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if h:
            size = wt.DWORD(1024)
            pbuf = ct.create_unicode_buffer(1024)
            if self.kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ct.byref(size)):
                path = pbuf.value
            self.kernel32.CloseHandle(h)
 
        if path not in self._names:
            desc = self._win_description(path) if path else None
            if desc and desc.lower().endswith(".exe"):
                desc = desc[:-4]
            self._names[path] = desc or (Path(path).stem if path else "Неизвестно")
        name = self._names[path]
        if Path(path).name.lower() == "applicationframehost.exe" and title:
            name = title  # приложения из Microsoft Store
        return {"pid": pid.value, "name": name, "title": title, "path": path}
 
    def _win_idle(self):
        lii = self.LASTINPUTINFO()
        lii.cbSize = self.ct.sizeof(lii)
        if self.user32.GetLastInputInfo(self.ct.byref(lii)):
            return ((self.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000
        return None
 
    def _get_hicon(self, path, size):
        ct, wt = self.ct, self.wt
        hicon, icon_id = wt.HICON(), wt.UINT()
        n = self.user32.PrivateExtractIconsW(path, 0, size, size, ct.byref(hicon), ct.byref(icon_id), 1, 0)
        if n and n != 0xFFFFFFFF and hicon:
            return hicon
        large, small = wt.HICON(), wt.HICON()
        if self.shell32.ExtractIconExW(path, 0, ct.byref(large), ct.byref(small), 1):
            if small:
                self.user32.DestroyIcon(small)
            if large:
                return large
        info = self.SHFILEINFOW()
        if self.shell32.SHGetFileInfoW(path, 0, ct.byref(info), ct.sizeof(info), 0x100) and info.hIcon:
            return info.hIcon
        return None
 
    def _render_icon(self, hicon, size, flags):
        """Рисует иконку в 32-битный DIB и возвращает BGRA-байты."""
        ct = self.ct
        u, g = self.user32, self.gdi32
        bmi = self.BMIH()
        bmi.biSize = ct.sizeof(bmi)
        bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = size, -size, 1, 32
        bits = ct.c_void_p()
        hdc = u.GetDC(None)
        mem = g.CreateCompatibleDC(hdc)
        hbmp = g.CreateDIBSection(hdc, ct.byref(bmi), 0, ct.byref(bits), None, 0)
        try:
            if not hbmp or not bits.value:
                return None
            old = g.SelectObject(mem, hbmp)
            u.DrawIconEx(mem, 0, 0, hicon, size, size, 0, None, flags)
            g.GdiFlush()
            data = bytearray(ct.string_at(bits.value, size * size * 4))
            g.SelectObject(mem, old)
            return data
        finally:
            if hbmp:
                g.DeleteObject(hbmp)
            g.DeleteDC(mem)
            u.ReleaseDC(None, hdc)
 
    def icon_rgba(self, path, size):
        """Иконка exe нужного размера -> RGBA-байты (size*size*4) или None."""
        if not self.win or not path:
            return None
        hicon = None
        try:
            hicon = self._get_hicon(path, size)
            if not hicon:
                return None
            px = self._render_icon(hicon, size, 3)           # DI_NORMAL
            if px is None:
                return None
            n = size * size
            if any(px[3::4]):
                # DrawIconEx даёт премультиплицированный альфа-канал — убираем
                for i in range(n):
                    a = px[i * 4 + 3]
                    if 0 < a < 255:
                        for j in range(3):
                            px[i * 4 + j] = min(255, px[i * 4 + j] * 255 // a)
            else:
                mask = self._render_icon(hicon, size, 1)     # DI_MASK: белое = прозрачно
                for i in range(n):
                    px[i * 4 + 3] = 0 if mask and mask[i * 4] > 127 else 255
            rgba = bytearray(len(px))
            rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = px[2::4], px[1::4], px[0::4], px[3::4]
            return bytes(rgba)
        except Exception:
            log_error()
            return None
        finally:
            if hicon:
                self.user32.DestroyIcon(hicon)
 
    # ---------- Linux (X11) ----------
    @staticmethod
    def _run(cmd):
        return subprocess.run(cmd, capture_output=True, text=True, timeout=1).stdout.strip()
 
    def _linux_active(self):
        wid = self._run(["xdotool", "getactivewindow"])
        if not wid:
            return None
        pid = int(self._run(["xdotool", "getwindowpid", wid]) or 0)
        title = self._run(["xdotool", "getwindowname", wid])
        name = Path(f"/proc/{pid}/comm").read_text().strip() if pid else "Неизвестно"
        return {"pid": pid, "name": name, "title": title, "path": ""}
 
    def _linux_idle(self):
        ms = self._run(["xprintidle"])
        return int(ms) / 1000 if ms.isdigit() else None
 
    # ---------- macOS ----------
    def _mac_active(self):
        script = ('tell application "System Events" to set p to first application process '
                  'whose frontmost is true\nreturn (name of p) & "|" & (unix id of p)')
        out = self._run(["osascript", "-e", script])
        if "|" not in out:
            return None
        name, pid = out.rsplit("|", 1)
        return {"pid": int(pid), "name": name, "title": "", "path": ""}
 
    # ---------- общий интерфейс ----------
    def active(self):
        try:
            if sys.platform == "win32":
                info = self._win_active() if self.win else None
            elif sys.platform == "darwin":
                info = self._mac_active()
            else:
                info = self._linux_active()
        except FileNotFoundError:
            return None
        except Exception:
            log_error()
            return None
        if info and info["pid"] == os.getpid():
            info["name"] = SELF_NAME
        return info
 
    def idle_seconds(self):
        try:
            if sys.platform == "win32" and self.win:
                return self._win_idle()
            if sys.platform.startswith("linux"):
                return self._linux_idle()
        except Exception:
            pass
        return None
 
 
# ====================================================================
#  Данные
# ====================================================================
 
def load_data():
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    data.setdefault("days", {})            # "YYYY-MM-DD" -> секунды в этом приложении
    data.setdefault("apps", {})            # "YYYY-MM-DD" -> {программа: секунды}
    data.setdefault("paths", {})           # программа -> путь к exe (для иконок)
    data.setdefault("goal_minutes", 10)
    data.setdefault("only_when_active", True)
    data.setdefault("idle_minutes", 5)     # 0 = не учитывать простой
    data.setdefault("theme", "light")
    return data
 
 
def save_data(data):
    try:
        tmp = DATA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(DATA_FILE)
    except Exception:
        log_error()
 
 
# ====================================================================
#  Вспомогательные функции
# ====================================================================
 
def fmt_time(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} ч {m:02d} мин"
    return f"{m}:{s:02d}"
 
 
def day_label(d):
    today = date.today()
    if d == today:
        return "Сегодня"
    if d == today - timedelta(days=1):
        return "Вчера"
    return f"{d.day} {MONTHS[d.month - 1]}"
 
 
def plural_days(n):
    if n % 10 == 1 and n % 100 != 11:
        return "день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "дня"
    return "дней"
 
 
def app_color(name):
    return PALETTE[sum(map(ord, name)) % len(PALETTE)]
 
 
def seconds_on(data, day):
    return data["days"].get(day.isoformat(), 0)
 
 
def goal_met(data, day):
    return seconds_on(data, day) >= data["goal_minutes"] * 60
 
 
def calc_streak(data):
    day = date.today()
    if not goal_met(data, day):
        day -= timedelta(days=1)
    streak = 0
    while goal_met(data, day):
        streak += 1
        day -= timedelta(days=1)
    return streak
 
 
def best_streak(data):
    days = sorted(date.fromisoformat(d) for d in data["days"] if goal_met(data, date.fromisoformat(d)))
    best = cur = 0
    prev = None
    for d in days:
        cur = cur + 1 if prev and d - prev == timedelta(days=1) else 1
        best = max(best, cur)
        prev = d
    return best
 
 
# ---------- рисование на Canvas ----------
 
def rrect(cv, x1, y1, x2, y2, r, fill, outline="", width=1, **kw):
    """Прямоугольник со скруглёнными углами."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, fill=fill, outline=outline or fill, width=width, **kw)
 
 
def draw_flame(cv, cx, cy, s, color, inner, **kw):
    outer = [(0, -.5), (.2, -.22), (.34, .02), (.36, .2), (.26, .4), (0, .5), (-.26, .4), (-.36, .2),
             (-.32, -.02), (-.2, .08), (-.16, -.2)]
    core = [(0, -.02), (.14, .18), (.14, .34), (0, .44), (-.14, .34), (-.14, .18)]
    cv.create_polygon([v for x, y in outer for v in (cx + x * s, cy + y * s)], smooth=True,
                      fill=color, outline="", **kw)
    cv.create_polygon([v for x, y in core for v in (cx + x * s, cy + y * s)], smooth=True,
                      fill=inner, outline="", **kw)
 
 
def draw_icon(cv, kind, cx, cy, color, bg, **kw):
    """Простые векторные иконки для боковой панели."""
    if kind == "overview":
        for dx, top in ((-7, 3), (0, -4), (7, -9)):
            rrect(cv, cx + dx - 2.5, cy + top, cx + dx + 2.5, cy + 9, 2, color, **kw)
    elif kind == "apps":
        for dx in (-5, 5):
            for dy in (-5, 5):
                rrect(cv, cx + dx - 4, cy + dy - 4, cx + dx + 4, cy + dy + 4, 3, color, **kw)
    elif kind == "settings":
        for dy, kx in ((-6, -3), (0, 4), (6, -5)):
            cv.create_line(cx - 9, cy + dy, cx + 9, cy + dy, fill=color, width=2, capstyle="round", **kw)
            cv.create_oval(cx + kx - 3, cy + dy - 3, cx + kx + 3, cy + dy + 3, fill=bg, outline=color,
                           width=2, **kw)
    elif kind == "moon":
        cv.create_oval(cx - 8, cy - 8, cx + 8, cy + 8, fill=color, outline="", **kw)
        cv.create_oval(cx - 3, cy - 12, cx + 11, cy + 2, fill=bg, outline="", **kw)
    elif kind == "sun":
        cv.create_oval(cx - 4.5, cy - 4.5, cx + 4.5, cy + 4.5, fill=color, outline="", **kw)
        for i in range(8):
            a = i * math.pi / 4
            cv.create_line(cx + 7 * math.cos(a), cy + 7 * math.sin(a), cx + 10 * math.cos(a),
                           cy + 10 * math.sin(a), fill=color, width=2, capstyle="round", **kw)
    elif kind == "menu":
        for dy in (-6, 0, 6):
            cv.create_line(cx - 8, cy + dy, cx + 8, cy + dy, fill=color, width=2, capstyle="round", **kw)
    elif kind == "collapse":
        cv.create_line(cx + 3, cy - 7, cx - 4, cy, cx + 3, cy + 7, fill=color, width=2,
                       capstyle="round", joinstyle="round", **kw)
 
 
# ====================================================================
#  Приложение
# ====================================================================
 
class TimeTrackerApp:
    def __init__(self, root):
        self.root = root
        self.data = load_data()
        self.detector = ActiveWindowDetector()
        self.focused = True
        self.last_tick = time.monotonic()
        self.last_save = time.monotonic()
        self.session_seconds = 0.0
        self.celebrated_today = goal_met(self.data, date.today())
        self.current = None
        self.in_self = False
        self.is_idle = False
        self.view_day = date.today()
        self.page = "overview"
        self.sb_expanded = False
        self.sb_hover = None
        self.icons = {}
        self._fonts = {}
 
        root.title("Трекер времени")
        root.geometry("560x680")
        root.minsize(460, 560)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<FocusIn>", lambda e: self._set_focus(True))
        root.bind("<FocusOut>", lambda e: self._set_focus(False))
        root.bind_all("<MouseWheel>", self._on_wheel)
        root.bind_all("<Button-4>", lambda e: self._scroll(-1))
        root.bind_all("<Button-5>", lambda e: self._scroll(1))
 
        self._build_ui()
        if self.data["theme"] == "dark":
            self._dark_titlebar(True)
        self.tick()
 
    @property
    def c(self):
        return THEMES[self.data["theme"]]
 
    def F(self, size, bold=False):
        return (FONT, size, "bold" if bold else "normal")
 
    def fit(self, text, font, maxw):
        """Обрезает текст с «…», чтобы он влез в maxw пикселей."""
        f = self._fonts.get(font)
        if f is None:
            f = self._fonts[font] = tkfont.Font(family=font[0], size=font[1], weight=font[2])
        if f.measure(text) <= maxw:
            return text
        while text and f.measure(text + "…") > maxw:
            text = text[:-1]
        return text + "…"
 
    # ================= построение интерфейса =================
    def _build_ui(self):
        c = self.c
        self.root.configure(bg=c["bg"])
 
        self.content = tk.Frame(self.root, bg=c["bg"])
        self.content.place(x=SIDEBAR_COLLAPSED, y=0, relheight=1, relwidth=1, width=-SIDEBAR_COLLAPSED)
 
        self.pages = {}
        for key, _ in PAGES:
            frame = tk.Frame(self.content, bg=c["bg"])
            frame.place(x=0, y=0, relwidth=1, relheight=1)
            cv = tk.Canvas(frame, bg=c["bg"], highlightthickness=0)
            cv.pack(fill="both", expand=True)
            cv.bind("<Configure>", lambda e, k=key: self._redraw(k))
            cv.bind("<Button-1>", lambda e: self._collapse_sidebar())
            self.pages[key] = (frame, cv)
 
        # кликабельные элементы на страницах
        apps_cv = self.pages["apps"][1]
        for tag, step in (("prev", -1), ("next", 1)):
            apps_cv.tag_bind(tag, "<Button-1>", lambda e, s=step: self._shift_day(s))
            apps_cv.tag_bind(tag, "<Enter>", lambda e: apps_cv.config(cursor="hand2"))
            apps_cv.tag_bind(tag, "<Leave>", lambda e: apps_cv.config(cursor=""))
        self._build_settings(self.pages["settings"][1])
 
        # боковая панель
        self.sidebar = tk.Canvas(self.root, bg=c["sidebar"], highlightthickness=0,
                                 width=SIDEBAR_COLLAPSED)
        self.sidebar.place(x=0, y=0, relheight=1, width=SIDEBAR_COLLAPSED)
        self.sidebar.bind("<Configure>", lambda e: self._draw_sidebar())
        self.sidebar.bind("<Motion>", self._sb_motion)
        self.sidebar.bind("<Leave>", lambda e: self._sb_set_hover(None))
        self.sidebar.bind("<Button-1>", self._sb_click)
 
        self.show_page(self.page)
 
    def _build_settings(self, cv):
        c = self.c
        self.goal_var = tk.IntVar(value=self.data["goal_minutes"])
        self.idle_var = tk.IntVar(value=self.data["idle_minutes"])
        self.goal_spin = self._spinbox(cv, self.goal_var, 1, 600, self._goal_changed)
        self.idle_spin = self._spinbox(cv, self.idle_var, 0, 120, self._idle_changed)
        self.goal_win = cv.create_window(0, 0, window=self.goal_spin, anchor="e")
        self.idle_win = cv.create_window(0, 0, window=self.idle_spin, anchor="e")
        for tag, cb in (("toggle_active", self._toggle_only_active),
                        ("seg_light", lambda: self.set_theme("light")),
                        ("seg_dark", lambda: self.set_theme("dark"))):
            cv.tag_bind(tag, "<Button-1>", lambda e, f=cb: f())
            cv.tag_bind(tag, "<Enter>", lambda e: cv.config(cursor="hand2"))
            cv.tag_bind(tag, "<Leave>", lambda e: cv.config(cursor=""))
 
    def _spinbox(self, parent, var, lo, hi, cb):
        c = self.c
        sp = tk.Spinbox(parent, from_=lo, to=hi, width=4, textvariable=var, command=cb,
                        font=self.F(12, True), justify="center",
                        bg=c["bg"], fg=c["text"], buttonbackground=c["card"],
                        insertbackground=c["text"], relief="flat", bd=0,
                        highlightthickness=1, highlightbackground=c["border"], highlightcolor=GREEN)
        sp.bind("<Return>", lambda e: cb())
        sp.bind("<FocusOut>", lambda e: cb())
        return sp
 
    def _dark_titlebar(self, on):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            val = ctypes.c_int(1 if on else 0)
            for attr in (20, 19):
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0:
                    break
            self.root.withdraw()
            self.root.deiconify()
        except Exception:
            log_error()
 
    def set_theme(self, theme):
        if theme == self.data["theme"]:
            return
        self.data["theme"] = theme
        save_data(self.data)
        for w in self.root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self._fonts.clear()
        self._build_ui()
        self._dark_titlebar(theme == "dark")
        self.refresh()
 
    # ================= боковая панель =================
    def _sb_items(self):
        h = self.sidebar.winfo_height() or 640
        items = [(key, label, key, 84 + i * 52) for i, (key, label) in enumerate(PAGES)]
        dark = self.data["theme"] == "dark"
        items.append(("theme", "Светлая тема" if dark else "Тёмная тема", "sun" if dark else "moon", h - 112))
        items.append(("toggle", "Свернуть" if self.sb_expanded else "Развернуть",
                      "collapse" if self.sb_expanded else "menu", h - 60))
        return items
 
    def _sb_hit(self, y):
        for key, _, _, iy in self._sb_items():
            if iy <= y <= iy + 42:
                return key
        return None
 
    def _sb_motion(self, e):
        key = self._sb_hit(e.y)
        self.sidebar.config(cursor="hand2" if key else "")
        self._sb_set_hover(key)
 
    def _sb_set_hover(self, key):
        if key != self.sb_hover:
            self.sb_hover = key
            self._draw_sidebar()
 
    def _sb_click(self, e):
        key = self._sb_hit(e.y)
        if key == "toggle":
            self.sb_expanded = not self.sb_expanded
            self._apply_sidebar_width()
        elif key == "theme":
            self.set_theme("light" if self.data["theme"] == "dark" else "dark")
        elif key:
            self.show_page(key)
            self._collapse_sidebar()
 
    def _collapse_sidebar(self):
        if self.sb_expanded:
            self.sb_expanded = False
            self._apply_sidebar_width()
 
    def _apply_sidebar_width(self):
        w = SIDEBAR_EXPANDED if self.sb_expanded else SIDEBAR_COLLAPSED
        self.sidebar.place_configure(width=w)
        self.sidebar.lift()          # раскрытая панель лежит поверх содержимого
        self._draw_sidebar()
 
    def _draw_sidebar(self):
        cv, c = self.sidebar, self.c
        cv.delete("all")
        w = SIDEBAR_EXPANDED if self.sb_expanded else SIDEBAR_COLLAPSED
        h = cv.winfo_height() or 640
        cv.create_rectangle(0, 0, w, h, fill=c["sidebar"], outline="")
        cv.create_line(w - 1, 0, w - 1, h, fill=c["border"])
 
        # логотип: зелёный квадрат с часами
        rrect(cv, 16, 18, 52, 54, 11, GREEN)
        cv.create_oval(24, 26, 44, 46, outline="white", width=2.5)
        cv.create_line(34, 36, 34, 30, fill="white", width=2.5, capstyle="round")
        cv.create_line(34, 36, 39, 39, fill="white", width=2.5, capstyle="round")
        if self.sb_expanded:
            cv.create_text(66, 36, text="Трекер", anchor="w", font=self.F(14, True), fill=c["text"])
 
        for key, label, icon, y in self._sb_items():
            active = key == self.page
            bg = c["sidebar"]
            if active:
                bg = c["active"]
            elif key == self.sb_hover:
                bg = c["hover"]
            if bg != c["sidebar"]:
                rrect(cv, 10, y, w - 10, y + 42, 12, bg)
            if active:
                rrect(cv, 0, y + 10, 4, y + 32, 2, GREEN)
            color = GREEN if active else (c["text"] if key == self.sb_hover else c["muted"])
            draw_icon(cv, icon, 34, y + 21, color, bg)
            if self.sb_expanded:
                cv.create_text(62, y + 21, text=label, anchor="w",
                               font=self.F(11, active), fill=GREEN if active else c["text"])
 
    def show_page(self, key):
        self.page = key
        self.pages[key][0].tkraise()
        self._draw_sidebar()
        self.refresh()
 
    # ================= прокрутка =================
    def _on_wheel(self, e):
        self._scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1))
 
    def _scroll(self, step):
        if isinstance(self.root.focus_get(), tk.Spinbox):
            return
        cv = self.pages[self.page][1]
        cv.yview_scroll(step * 2, "units")
 
    # ================= события =================
    def _set_focus(self, value):
        self.focused = value
 
    def _goal_changed(self):
        try:
            g = max(1, int(self.goal_var.get()))
        except (tk.TclError, ValueError):
            g = self.data["goal_minutes"]
        self.goal_var.set(g)
        self.data["goal_minutes"] = g
        self.celebrated_today = goal_met(self.data, date.today())
        save_data(self.data)
 
    def _idle_changed(self):
        try:
            v = max(0, int(self.idle_var.get()))
        except (tk.TclError, ValueError):
            v = self.data["idle_minutes"]
        self.idle_var.set(v)
        self.data["idle_minutes"] = v
        save_data(self.data)
 
    def _toggle_only_active(self):
        self.data["only_when_active"] = not self.data["only_when_active"]
        save_data(self.data)
        self._redraw("settings")
 
    def _shift_day(self, step):
        new = self.view_day + timedelta(days=step)
        if new <= date.today():
            self.view_day = new
            self.pages["apps"][1].yview_moveto(0)
            self.refresh()
 
    def is_counting(self):
        if self.root.state() == "iconic":
            return False
        return self.focused or not self.data["only_when_active"]
 
    # ================= основной цикл =================
    def tick(self):
        try:
            self._tick()
        except Exception:
            log_error()
        self.root.after(1000, self.tick)
 
    def _tick(self):
        now = time.monotonic()
        delta = now - self.last_tick
        self.last_tick = now
        key = date.today().isoformat()
        valid = delta < 5
 
        if valid and self.is_counting():
            self.data["days"][key] = self.data["days"].get(key, 0) + delta
            self.session_seconds += delta
 
        info = self.detector.active()
        idle = self.detector.idle_seconds()
        limit = self.data["idle_minutes"] * 60
        self.is_idle = bool(limit and idle is not None and idle >= limit)
        self.in_self = bool(info and info["name"] == SELF_NAME)
        if info and not self.in_self:
            self.current = info
            if info.get("path") and self.data["paths"].get(info["name"]) != info["path"]:
                self.data["paths"][info["name"]] = info["path"]
                self.icons = {k: v for k, v in self.icons.items() if k[0] != info["name"]}
            if valid and not self.is_idle:
                apps = self.data["apps"].setdefault(key, {})
                apps[info["name"]] = apps.get(info["name"], 0) + delta
 
        if self.view_day > date.today():
            self.view_day = date.today()
        if now - self.last_save > 10:
            save_data(self.data)
            self.last_save = now
 
        if not self.celebrated_today and goal_met(self.data, date.today()):
            self.celebrated_today = True
            self.celebrate(calc_streak(self.data))
 
        self.refresh()
 
    def refresh(self):
        if self.page != "settings":
            self._redraw(self.page)
 
    def _redraw(self, key):
        try:
            {"overview": self._draw_overview, "apps": self._draw_apps,
             "settings": self._draw_settings}[key]()
        except Exception:
            log_error()
 
    # ================= иконки программ =================
    def get_icon(self, name, size):
        k = (name, size)
        if k in self.icons:
            return self.icons[k]
        path = self.data["paths"].get(name)
        if not path:
            return None                      # путь ещё не известен — попробуем позже
        img = None
        rgba = self.detector.icon_rgba(path, size)
        if rgba:
            try:
                img = tk.PhotoImage(data=base64.b64encode(rgba_to_png(size, size, rgba)).decode())
            except tk.TclError:
                log_error()
        self.icons[k] = img
        return img
 
    def draw_app_icon(self, cv, x, y, size, name):
        img = self.get_icon(name, size)
        if img:
            cv.create_image(x + size / 2, y + size / 2, image=img)
        else:
            rrect(cv, x, y, x + size, y + size, size * 0.3, app_color(name))
            cv.create_text(x + size / 2, y + size / 2, text=(name[:1] or "?").upper(),
                           fill="white", font=self.F(max(8, int(size * 0.4)), True))
 
    # ================= страница «Обзор» =================
    def _page_header(self, cv, title, subtitle):
        c = self.c
        cv.create_text(28, 24, text=title, anchor="nw", font=self.F(20, True), fill=c["text"])
        cv.create_text(29, 60, text=subtitle, anchor="nw", font=self.F(10), fill=c["muted"])
 
    def _card(self, cv, x1, y1, x2, y2, r=18, outline=None, width=1):
        c = self.c
        return rrect(cv, x1, y1, x2, y2, r, c["card"], outline=outline or c["border"], width=width)
 
    def _pill(self, cv, x2, y, text, color, dot=True):
        """Маленькая «таблетка»-статус, прижатая правым краем к x2."""
        f = self.F(9, True)
        tw = tkfont.Font(family=f[0], size=f[1], weight=f[2]).measure(text)
        x1 = x2 - tw - (30 if dot else 20)
        rrect(cv, x1, y, x2, y + 24, 12, self.c["bg"])
        if dot:
            cv.create_oval(x1 + 10, y + 8, x1 + 18, y + 16, fill=color, outline="")
        cv.create_text(x2 - 10, y + 12, text=text, anchor="e", font=f, fill=color)
 
    def _draw_overview(self):
        cv, c = self.pages["overview"][1], self.c
        cv.delete("all")
        W = max(cv.winfo_width(), 380)
        pad = 28
        today = date.today()
        secs = seconds_on(self.data, today)
        goal = self.data["goal_minutes"] * 60
        streak = calc_streak(self.data)
        met = secs >= goal
 
        self._page_header(cv, "Обзор", f"{WEEKDAYS_FULL[today.weekday()]}, {today.day} {MONTHS[today.month - 1]}")
 
        # серия дней — справа от заголовка
        sf = self.F(16, True)
        sw = tkfont.Font(family=sf[0], size=sf[1], weight=sf[2]).measure(str(streak))
        x1 = W - pad - sw - 54
        rrect(cv, x1, 26, W - pad, 66, 20, c["card"], outline=c["border"])
        draw_flame(cv, x1 + 24, 46, 26, ORANGE if met else c["muted"],
                   ORANGE_LIGHT if met else c["track"])
        cv.create_text(W - pad - 16, 46, text=str(streak), anchor="e", font=sf,
                       fill=ORANGE if met else c["muted"])
 
        # главная карточка
        y = 92
        self._card(cv, pad, y, W - pad, y + 158)
        cv.create_text(pad + 22, y + 22, text="СЕГОДНЯ В ПРИЛОЖЕНИИ", anchor="w",
                       font=self.F(9, True), fill=c["muted"])
        if self.is_counting():
            self._pill(cv, W - pad - 16, y + 10, "Идёт отсчёт", GREEN)
        else:
            self._pill(cv, W - pad - 16, y + 10, "Пауза", c["muted"])
        cv.create_text(pad + 20, y + 40, text=fmt_time(secs), anchor="nw", font=self.F(34, True),
                       fill=c["text"])
 
        bx1, bx2, by = pad + 22, W - pad - 22, y + 104
        rrect(cv, bx1, by, bx2, by + 16, 8, c["track"])
        frac = min(secs / goal, 1.0)
        if frac > 0:
            fx = bx1 + max(16, (bx2 - bx1) * frac)
            rrect(cv, bx1, by, fx, by + 16, 8, GREEN)
            if fx - bx1 > 30:
                rrect(cv, bx1 + 7, by + 3, fx - 7, by + 7, 2, c["shine"])
        goal_text = "Цель на сегодня выполнена!" if met else f"До цели {fmt_time(goal - secs)}"
        cv.create_text(bx1, y + 138, text=goal_text, anchor="w", font=self.F(10, met),
                       fill=GREEN if met else c["muted"])
        cv.create_text(bx2, y + 138, text=f"Сессия {fmt_time(self.session_seconds)}", anchor="e",
                       font=self.F(10), fill=c["muted"])
 
        # график за 7 дней
        y += 174
        self._card(cv, pad, y, W - pad, y + 204)
        cv.create_text(pad + 22, y + 24, text="Последние 7 дней", anchor="w", font=self.F(11, True),
                       fill=c["text"])
        days = [today - timedelta(days=i) for i in range(6, -1, -1)]
        values = [seconds_on(self.data, d) for d in days]
        vmax = max(max(values), goal) * 1.15 or 1
        top, bottom = y + 56, y + 168
        cx1, cx2 = pad + 16, W - pad - 16
        slot = (cx2 - cx1) / 7
        gy = bottom - (bottom - top) * goal / vmax
        cv.create_line(cx1 + 6, gy, cx2 - 6, gy, fill=ORANGE, dash=(4, 4))
        cv.create_text(cx2 - 6, gy - 9, text=f"цель {self.data['goal_minutes']} мин", anchor="e",
                       font=self.F(8), fill=ORANGE)
        for i, (d, v) in enumerate(zip(days, values)):
            x = cx1 + slot * i + slot / 2
            bw = min(26, slot * 0.5)
            bh = max((bottom - top) * v / vmax, 8)
            color = GREEN if v >= goal else (c["partial"] if v > 0 else c["track"])
            rrect(cv, x - bw / 2, bottom - bh, x + bw / 2, bottom, 6, color)
            if v >= 60:
                cv.create_text(x, bottom - bh - 9, text=f"{int(v // 60)}м", font=self.F(8), fill=c["muted"])
            is_today = d == today
            cv.create_text(x, bottom + 18, text="Сег" if is_today else WEEKDAYS[d.weekday()],
                           font=self.F(9, is_today), fill=c["text"] if is_today else c["muted"])
 
        # три карточки статистики
        y += 220
        gap = 12
        cw = (W - 2 * pad - 2 * gap) / 3
        week = sum(seconds_on(self.data, today - timedelta(days=i)) for i in range(7))
        stats = [("Рекорд серии", f"{best_streak(self.data)}", True),
                 ("Всего", fmt_time(sum(self.data["days"].values())), False),
                 ("За неделю", fmt_time(week), False)]
        for i, (title, value, flame) in enumerate(stats):
            x1 = pad + i * (cw + gap)
            self._card(cv, x1, y, x1 + cw, y + 78, 16)
            vf = self.F(15, True)
            if flame:
                vw = tkfont.Font(family=vf[0], size=vf[1], weight=vf[2]).measure(value)
                draw_flame(cv, x1 + cw / 2 - vw / 2 - 8, y + 30, 20, ORANGE, ORANGE_LIGHT)
                cv.create_text(x1 + cw / 2 + 6, y + 30, text=value, font=vf, fill=c["text"])
            else:
                cv.create_text(x1 + cw / 2, y + 30, text=self.fit(value, vf, cw - 12), font=vf,
                               fill=c["text"])
            cv.create_text(x1 + cw / 2, y + 56, text=title, font=self.F(9), fill=c["muted"])
 
        h = y + 78 + pad
        cv.config(scrollregion=(0, 0, W, max(h, cv.winfo_height())))
 
    # ================= страница «Программы» =================
    def _day_apps(self, day):
        apps = self.data["apps"].get(day.isoformat(), {})
        return {k: v for k, v in apps.items() if k != SELF_NAME and v >= MIN_SHOW_SECONDS}
 
    def _draw_apps(self):
        cv, c = self.pages["apps"][1], self.c
        cv.delete("all")
        W = max(cv.winfo_width(), 380)
        pad = 28
        apps = self._day_apps(self.view_day)
        items = sorted(apps.items(), key=lambda kv: -kv[1])
        total = sum(apps.values())
        today = date.today()
 
        self._page_header(cv, "Программы", f"Всего за компьютером: {fmt_time(total)}")
 
        # переключатель дня
        nx2, nx1 = W - pad, W - pad - 168
        rrect(cv, nx1, 26, nx2, 64, 19, c["card"], outline=c["border"])
        cv.create_text((nx1 + nx2) / 2, 45, text=day_label(self.view_day), font=self.F(10, True),
                       fill=c["text"])
        for tag, x, ch, enabled in (("prev", nx1 + 20, "‹", True),
                                    ("next", nx2 - 20, "›", self.view_day < today)):
            col = c["text"] if enabled else c["track"]
            cv.create_oval(x - 14, 31, x + 14, 59, fill=c["card"], outline="", tags=(tag,) if enabled else ())
            cv.create_text(x, 43, text=ch, font=self.F(18, True), fill=col, tags=(tag,) if enabled else ())
 
        # карточка «сейчас открыто»
        y = 92
        self._card(cv, pad, y, W - pad, y + 112, outline=BLUE, width=2)
        if self.current:
            name = self.current["name"]
            self.draw_app_icon(cv, pad + 20, y + 32, 48, name)
            tx = pad + 86
            head = "ПОСЛЕДНЯЯ ПРОГРАММА" if self.in_self else "СЕЙЧАС ОТКРЫТО"
            cv.create_text(tx, y + 22, text=head, anchor="w", font=self.F(9, True), fill=BLUE)
            maxw = W - pad - 20 - tx
            cv.create_text(tx, y + 48, text=self.fit(name, self.F(16, True), maxw), anchor="w",
                           font=self.F(16, True), fill=c["text"])
            cv.create_text(tx, y + 72, text=self.fit(self.current["title"] or "—", self.F(9), maxw),
                           anchor="w", font=self.F(9), fill=c["muted"])
            today_apps = self._day_apps(today)
            cv.create_text(tx, y + 93, text=f"Сегодня: {fmt_time(today_apps.get(name, 0))}", anchor="w",
                           font=self.F(10, True), fill=c["text"])
        else:
            cv.create_text(pad + 22, y + 44, text="Переключитесь на любую программу", anchor="w",
                           font=self.F(13, True), fill=c["text"])
            cv.create_text(pad + 22, y + 70, text="Трекер сам себя не учитывает", anchor="w",
                           font=self.F(10), fill=c["muted"])
        if self.is_idle:
            self._pill(cv, W - pad - 14, y + 10, "Бездействие", ORANGE)
        elif self.in_self or not self.current:
            self._pill(cv, W - pad - 14, y + 10, "Пауза", c["muted"])
        else:
            self._pill(cv, W - pad - 14, y + 10, "Идёт отсчёт", GREEN)
 
        # список
        y += 132
        cv.create_text(pad + 2, y, text=f"ПРОГРАММЫ · {day_label(self.view_day).upper()}", anchor="w",
                       font=self.F(9, True), fill=c["muted"])
        y += 16
        if not items:
            self._card(cv, pad, y, W - pad, y + 80, 16)
            cv.create_text(W / 2, y + 40, text="За этот день данных нет", font=self.F(11), fill=c["muted"])
            y += 80
        top_val = items[0][1] if items else 1
        cur = self.current["name"] if (self.current and self.view_day == today and not self.in_self) else None
        for name, sec in items:
            self._card(cv, pad, y, W - pad, y + 62, 16, outline=GREEN if name == cur else None,
                       width=2 if name == cur else 1)
            self.draw_app_icon(cv, pad + 14, y + 15, 32, name)
            tx = pad + 60
            tf = self.F(10, True)
            right = f"{fmt_time(sec)}"
            pct = f"{sec / total * 100:.0f}%"
            cv.create_text(W - pad - 16, y + 20, text=pct, anchor="e", font=self.F(9), fill=c["muted"])
            cv.create_text(W - pad - 52, y + 20, text=right, anchor="e", font=tf, fill=c["text"])
            cv.create_text(tx, y + 20, text=self.fit(name, tf, W - pad - 140 - tx), anchor="w",
                           font=tf, fill=c["text"])
            bx2 = W - pad - 16
            rrect(cv, tx, y + 38, bx2, y + 46, 4, c["track"])
            rrect(cv, tx, y + 38, tx + max((bx2 - tx) * sec / top_val, 8), y + 46, 4, app_color(name))
            y += 72
        cv.config(scrollregion=(0, 0, W, max(y + pad, cv.winfo_height())))
 
    # ================= страница «Настройки» =================
    def _draw_settings(self):
        cv, c = self.pages["settings"][1], self.c
        cv.delete("draw")
        W = max(cv.winfo_width(), 380)
        pad = 28
        T = ("draw",)
        cv.create_text(28, 24, text="Настройки", anchor="nw", font=self.F(20, True), fill=c["text"], tags=T)
        cv.create_text(29, 60, text="Сохраняются автоматически", anchor="nw", font=self.F(10),
                       fill=c["muted"], tags=T)
 
        rows = [
            ("Дневная цель", "Сколько минут в день провести в приложении", "goal"),
            ("Только активное окно", "Считать время, лишь когда трекер на переднем плане", "toggle"),
            ("Пауза при бездействии", "Минут без мыши и клавиатуры, 0 — выключено", "idle"),
            ("Тема оформления", "Светлая или тёмная", "theme"),
        ]
        y = 92
        for title, desc, kind in rows:
            rrect(cv, pad, y, W - pad, y + 76, 16, c["card"], outline=c["border"], tags=T)
            cv.create_text(pad + 20, y + 26, text=title, anchor="w", font=self.F(11, True),
                           fill=c["text"], tags=T)
            right = W - pad - 20
            ctrl_w = 170 if kind == "theme" else 90
            cv.create_text(pad + 20, y + 50, text=self.fit(desc, self.F(9), right - ctrl_w - pad - 30),
                           anchor="w", font=self.F(9), fill=c["muted"], tags=T)
            cy = y + 38
            if kind == "goal":
                cv.coords(self.goal_win, right, cy)
            elif kind == "idle":
                cv.coords(self.idle_win, right, cy)
            elif kind == "toggle":
                on = self.data["only_when_active"]
                tg = ("draw", "toggle_active")
                rrect(cv, right - 48, cy - 13, right, cy + 13, 13, GREEN if on else c["track"], tags=tg)
                kx = right - 13 if on else right - 35
                cv.create_oval(kx - 10, cy - 10, kx + 10, cy + 10, fill="white", outline="", tags=tg)
            elif kind == "theme":
                dark = self.data["theme"] == "dark"
                rrect(cv, right - 170, cy - 16, right, cy + 16, 16, c["bg"], outline=c["border"], tags=T)
                for i, (key, label) in enumerate((("light", "Светлая"), ("dark", "Тёмная"))):
                    x1 = right - 170 + i * 85
                    sel = (key == "dark") == dark
                    tg = ("draw", f"seg_{key}")
                    rrect(cv, x1 + 3, cy - 13, x1 + 82, cy + 13, 13, GREEN if sel else c["bg"], tags=tg)
                    cv.create_text(x1 + 42.5, cy, text=label, font=self.F(9, True),
                                   fill="white" if sel else c["muted"], tags=tg)
            y += 88
        cv.create_text(pad + 2, y + 8, text=f"Данные: {DATA_FILE}", anchor="w", font=self.F(8),
                       fill=c["muted"], tags=T)
        cv.config(scrollregion=(0, 0, W, max(y + 40, cv.winfo_height())))
 
    # ================= праздник =================
    def celebrate(self, streak):
        c = self.c
        win = tk.Toplevel(self.root)
        win.title("Цель выполнена!")
        win.configure(bg=c["card"])
        win.resizable(False, False)
        win.transient(self.root)
        cv = tk.Canvas(win, width=300, height=250, bg=c["card"], highlightthickness=0)
        cv.pack()
        draw_flame(cv, 150, 70, 90, ORANGE, ORANGE_LIGHT)
        cv.create_text(150, 145, text=str(streak), font=self.F(32, True), fill=ORANGE)
        cv.create_text(150, 185, text=f"{plural_days(streak)} подряд!", font=self.F(15, True), fill=c["text"])
        cv.create_text(150, 215, text="Дневная цель выполнена. Так держать!", font=self.F(10), fill=c["muted"])
        tk.Button(win, text="ПРОДОЛЖИТЬ", font=self.F(11, True), bg=GREEN, fg="white",
                  activebackground=GREEN_DARK, activeforeground="white", relief="flat", bd=0,
                  cursor="hand2", pady=10, command=win.destroy).pack(fill="x", padx=30, pady=(0, 24))
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + 100
        win.geometry(f"+{x}+{y}")
 
    def on_close(self):
        save_data(self.data)
        self.root.destroy()
 
 
if __name__ == "__main__":
    root = tk.Tk()
    TimeTrackerApp(root)
    root.mainloop()
 