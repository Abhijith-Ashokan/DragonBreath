"""Reproduce the README previews with the same renderer as the GTK drawing area."""
from pathlib import Path
import cairo
from gl63_control.profiles import CPU_T,GPU_T,GPU
from desktop.plots import draw_curve

def preview(path, speeds, gpu, focus):
    surface=cairo.ImageSurface(cairo.FORMAT_ARGB32,1520,284)
    c=cairo.Context(surface)
    c.scale(2,2)
    c.set_source_rgb(.165,.16,.18)
    c.paint()
    draw_curve(c,760,142,speeds,GPU_T if gpu else CPU_T,gpu,True,focus)
    surface.write_to_png(str(path))

if __name__=='__main__':
    docs=Path(__file__).parent/'docs'
    docs.mkdir(exist_ok=True)
    preview(docs/'steady-cpu.png',[40,40,47,54,61,68,75],False,0)
    preview(docs/'stored-gpu.png',GPU,True,3)
