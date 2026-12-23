"""One geometry for curve painting, hit testing and the draggable points."""
import math

TOP, FOOT, RADIUS = 24, 29, 17


def point_xy(w, h, index, percent):
    return ((index + 0.5) * w / 7, TOP + max(1, h - TOP - FOOT) * (1 - percent / 100))


def hit_test(w, h, speeds, x, y):
    for j, speed in enumerate(speeds):
        if math.dist((x, y), point_xy(w, h, j, speed)) <= RADIUS:
            return j
    return None


def adjust(speeds, floors, index, requested):
    """Use the same constraints for keyboard, pointer and slider edits."""
    value = min(100, max(floors[index], round(requested)))
    if index == 0 and value < floors[1]:
        value = floors[1] if value >= floors[1] / 2 else 0
    return [min(v, value) if i < index else max(v, value) if i > index else value
            for i, v in enumerate(speeds)]


def drag_values(original, floors, index, dy, height):
    # Recompute from the gesture's original curve so overshooting is reversible.
    return adjust(original, floors, index, original[index] - 100 * dy / max(1, height - TOP - FOOT))


def colors(gpu, dark):
    hue = ((.19,.83,.76) if dark else (.00,.47,.45)) if gpu else (
           (1.,.43,.39) if dark else (.79,.17,.22))
    return hue, ((.98,.97,1.) if dark else (.06,.07,.12))


def caption(c, x, y, text, size, bold=False):
    c.select_font_face('Sans', 0, int(bold))
    c.set_font_size(size)
    ext = c.text_extents(text)
    c.move_to(round(x-ext[2]/2-ext[0]), round(y-ext[3]/2-ext[1]))
    c.show_text(text)


def grid(c,w,ys,ink):
    c.set_line_width(1)
    c.set_source_rgba(*ink,.11)
    for y in ys:
        c.move_to(6,round(y)+.5)
        c.line_to(w-6,round(y)+.5)
    c.stroke()


def trace(c, pts, floor, hue, top):
    if not pts:
        return
    import cairo
    gradient=cairo.LinearGradient(0,top,0,floor)
    gradient.add_color_stop_rgba(0,*hue,.29)
    gradient.add_color_stop_rgba(1,*hue,.025)
    c.move_to(*pts[0])
    for pt in pts[1:]:
        c.line_to(*pt)
    c.set_source_rgb(*hue)
    c.set_line_width(2.4)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.stroke_preserve()
    c.line_to(pts[-1][0],floor)
    c.line_to(pts[0][0],floor)
    c.close_path()
    c.set_source(gradient)
    c.fill()


def draw_curve(c,w,h,speeds,temps,gpu,dark,focus=None):
    if w<20 or h<=TOP+FOOT:
        return
    hue,ink=colors(gpu,dark)
    c.save()
    pts=[point_xy(w,h,i,v) for i,v in enumerate(speeds)]
    if focus is not None:
        c.set_source_rgba(*hue,.09)
        c.rectangle(focus*w/7+4,0,w/7-8,h)
        c.fill()
    grid(c,w,[point_xy(w,h,0,v)[1] for v in (0,25,50,75,100)],ink)
    trace(c,pts,h-FOOT,hue,TOP)
    for i,(x,y) in enumerate(pts):
        active=i==focus
        c.set_source_rgba(*hue,.20 if active else .10)
        c.arc(x,y,12 if active else 9,0,2*math.pi)
        c.fill()
        c.set_source_rgb(*hue)
        c.arc(x,y,6 if active else 5,0,2*math.pi)
        c.fill()
        c.set_source_rgb(*((.12,.12,.15) if dark else (1,1,1)))
        c.arc(x,y,2.4,0,2*math.pi)
        c.fill()
        c.set_source_rgb(*(hue if active else ink))
        caption(c,x,y-15,f'{speeds[i]}%',12,True)
        c.set_source_rgba(*ink,.92 if active else .72)
        temp=f'<= {temps[0]}' if not i else f'> {temps[i-1]}'
        caption(c,x,h-10,temp+' °C',11,active)
    c.restore()


def draw_history(c,w,h,samples,gpu,dark,temperature):
    if w<12 or h<16:
        return
    c.save()
    hue,ink=colors(gpu,dark)
    grid(c,w,(6,h/2,h-6),ink)
    top=100 if temperature else max(6000,max(samples,default=0))
    pts=[(6+(w-12)*(i+60-len(samples))/59, h-6-(h-12)*max(0,min(top,v))/top)
         for i,v in enumerate(samples)]
    trace(c,pts,h-4,hue,4)
    if pts:
        c.set_source_rgb(*hue)
        c.arc(*pts[-1],3.5,0,2*math.pi)
        c.fill()
    c.restore()
