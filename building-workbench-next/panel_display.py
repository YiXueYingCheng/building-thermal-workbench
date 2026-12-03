"""Sizing for the Windows desktop panel, in the current monitor's physical pixels."""
import ctypes
from ctypes import wintypes
import re
import sys


def enable_monitor_scaling():
    if sys.platform == 'win32':
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            ctypes.windll.user32.SetProcessDPIAware()


class MonitorInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                ('work', wintypes.RECT), ('flags', wintypes.DWORD)]


def monitor(window):
    fallback = (0, 0, window.winfo_screenwidth(), window.winfo_screenheight())
    if sys.platform != 'win32':
        return round(window.winfo_fpixels('1i')), fallback
    user = ctypes.windll.user32
    hwnd = wintypes.HWND(window.winfo_id())
    dpi = user.GetDpiForWindow(hwnd) if hasattr(user, 'GetDpiForWindow') else 0
    user.MonitorFromWindow.restype = wintypes.HANDLE
    handle = user.MonitorFromWindow(hwnd, 2)
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    if handle and user.GetMonitorInfoW(wintypes.HANDLE(handle), ctypes.byref(info)):
        r = info.work
        fallback = r.left, r.top, r.right, r.bottom
    return dpi or round(window.winfo_fpixels('1i')), fallback


def window_size(dpi, work, geometry='', saved_dpi=96):
    scale = dpi / 96
    left, top, right, bottom = work
    max_w = max(1, right-left-round(24*scale))
    max_h = max(1, bottom-top-round(60*scale))
    min_w = min(max_w, round(450*scale))
    min_h = min(max_h, round(370*scale))
    size = re.match(r'^(\d+)x(\d+)', geometry)
    if size and saved_dpi > 0:
        width, height = (round(int(v)*dpi/saved_dpi) for v in size.groups())
    else:
        width, height = round(900*scale), round(630*scale)
    return (min_w, min_h), (min(max_w, max(min_w,width)), min(max_h,max(min_h,height)))


def fit_geometry(size, work, dpi, position=None):
    left,top,right,bottom = work
    width,height = size
    # Leave room for Windows' title bar, resize border and taskbar.
    last_x = max(left,right-width-round(16*dpi/96))
    last_y = max(top,bottom-height-round(44*dpi/96))
    x,y = position if position else ((left+last_x)//2,(top+last_y)//2)
    return f'{width}x{height}+{min(last_x,max(left,x))}+{min(last_y,max(top,y))}'

