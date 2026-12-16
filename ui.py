"""Window placement: every window opens in the centre of the screen, so calibration, n-back,
check-ins and pop-ups all use the same gaze direction (see face_logger calibration)."""


def centre(win, w=None, h=None):
    """Centre a tkinter window. Without w/h, use the size its widgets need."""
    win.update_idletasks()
    w = w or win.winfo_reqwidth()
    h = h or win.winfo_reqheight()
    x = (win.winfo_screenwidth() - w) // 2
    y = (win.winfo_screenheight() - h) // 2
    win.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")


def screen_size():
    """(width, height) of the main screen, for non-tkinter windows such as OpenCV's."""
    import tkinter as tk
    r = tk.Tk()
    r.withdraw()
    size = r.winfo_screenwidth(), r.winfo_screenheight()
    r.destroy()
    return size
