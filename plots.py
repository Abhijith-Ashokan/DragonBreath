"""Cairo rendering independent of the UI and EC."""
import math
def draw(ctx,w,h,points,color,dark,history=False,temperature=False):
    if w<10 or h<10:
        return
    hue=(.97,.36,.33) if color=='cpu' else (.04,.67,.67)
    ink=(1,1,1) if dark else (.05,.08,.14)
    ctx.save()
    ctx.set_line_width(1)
    ctx.set_source_rgba(*ink,.12)
    for i in range(3):
        y=7+(h-14)*i/2
        ctx.move_to(4,y); ctx.line_to(w-4,y)
    ctx.stroke()
    steps=59 if history else 6
    top=max(6000,max(points,default=0)) if history and not temperature else 100
    inset=6 if history else (w-4*6)/14
    xy=[(inset+(w-2*inset)*(i+(60-len(points) if history else 0))/steps,
         h-7-(h-14)*v/top) for i,v in enumerate(points)]
    if xy:
        ctx.move_to(*xy[0])
        for x,y in xy[1:]:
            ctx.line_to(x,y)
        ctx.set_source_rgb(*hue)
        ctx.set_line_width(2.5)
        ctx.stroke_preserve()
        ctx.line_to(xy[-1][0],h-4)
        ctx.line_to(xy[0][0],h-4)
        ctx.close_path()
        ctx.set_source_rgba(*hue,.12)
        ctx.fill()
        for x,y in xy[-1:] if history else xy:
            ctx.arc(x,y,3.8,0,2*math.pi)
            ctx.set_source_rgb(*hue)
            ctx.fill()
    ctx.restore()
