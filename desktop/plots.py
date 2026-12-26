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


def draw_curve(c,w,h,speeds,temps,gpu,dark,focus=None,*,running=None):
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
    # Horizontal segments represent the discrete firmware steps.
    steps = [pts[0]]
    for previous, point in zip(pts, pts[1:]):
        steps.extend(((point[0], previous[1]), point))
    trace(c, steps, h-FOOT, hue, TOP)
    # This is a reference in the first temperature band, never a drag target.
    if running is not None and not gpu and speeds[0] != running:
        x,y = point_xy(w,h,0,running)
        c.save()
        c.set_source_rgba(*hue,.95)
        c.set_line_width(1.6)
        c.set_dash([4,3])
        c.move_to(8,y)
        c.line_to(2*x-8,y)
        c.stroke()
        caption(c,x,y-12 if speeds[0] < running else y+12,f'{running}% running',11,True)
        c.restore()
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
        text=f'{speeds[i]}%'
        if not i and not gpu and running == speeds[0]:
            text+=' running'
        caption(c,x,y-15,text,12,True)
        c.set_source_rgba(*ink,.92 if active else .72)
        # Cairo's simple text API does not fall back for missing math glyphs.
        temp=f'Up to {temps[0]}' if not i else f'> {temps[i-1]}'
        caption(c,x,h-10,temp+' °C',11,active)
    c.restore()


def draw_history(c,w,h,samples,gpu,dark,temperature):
    if w<12 or h<16:
        return
    c.save()
    hue,ink=colors(gpu,dark)
    grid(c,w,(6,h/2,h-6),ink)
    top=max(60,max(samples,default=0)) if temperature else max(6000,max(samples,default=0))
    pts=[(6+(w-12)*(i+60-len(samples))/59, h-6-(h-12)*max(0,min(top,v))/top)
         for i,v in enumerate(samples)]
    trace(c,pts,h-4,hue,4)
    if pts:
        c.set_source_rgb(*hue)
        c.arc(*pts[-1],3.5,0,2*math.pi)
        c.fill()
    c.restore()


def bounds(width, mini=False):
    return (6, width-6) if mini else (60, width-32)


def sample_index(width, x, count, capacity=60, mini=False):
    """Match the right-aligned plot. Empty slots have no sample to show."""
    left, right = bounds(width, mini)
    if not count or right <= left or x < left-4 or x > right+4:
        return None
    slot = round((max(left, min(x, right))-left) * (capacity-1) / (right-left))
    index = slot - (capacity-count)
    return index if 0 <= index < count else None


def time_ticks(width, stamps, capacity):
    """Use actual sample slots and keep each label clear of its neighbours."""
    if not stamps:
        return
    left, right = bounds(width)
    span = (right-left) * (len(stamps)-1) / (capacity-1)
    intervals = min(4, len(stamps)-1, int(span/75))
    for n in range(intervals+1):
        offset = round((len(stamps)-1) * (intervals-n) / max(1,intervals))
        yield right - (right-left) * offset / (capacity-1), stamps[-1-offset].strftime('%H:%M:%S')


def sample_tip(stamp, cpu, cr, gpu, gr):
    def reading(value, unit):
        return '—' if value is None else f'{value:,} {unit}'
    return (stamp.strftime('%Y-%m-%d  %H:%M:%S') +
            f"\nCPU   {reading(cpu, '°C')}   ·   {reading(cr, 'RPM')}" +
            f"\nGPU   {reading(gpu, '°C')}   ·   {reading(gr, 'RPM')}")


def curve_tip(speeds, temps, chip, index):
    low = temps[index-1]+1 if index else None
    band = (f'Up to {temps[0]}' if not index else
            f'{low}–{temps[index]}' if index < len(temps) else f'{low} and above')
    return f'{chip}  ·  {band} °C  ·  {speeds[index]}%'


def draw_series(c, w, h, data, dark, temperature, capacity=60, stamps=None):
    """Two independent traces share one scale. Missing readings break the line."""
    if w < 160 or h < 70:
        return
    c.save()
    left, right = bounds(w)
    top, bottom = 12, h - 26
    values = [value for row in data for value in row if value is not None]
    if temperature:
        lo = max(0, (min(values, default=30) // 10 - 1) * 10)
        hi = max(lo + 30, (max(values, default=60) // 10 + 1) * 10)
    else:
        lo = 0
        hi = max(2400, math.ceil(max(values, default=0) / 600) * 600)
    _, ink = colors(False, dark)
    for index in range(3):
        y = top + index * (bottom - top) / 2
        value = hi - index * (hi - lo) / 2
        c.set_source_rgba(*ink, .12)
        c.set_line_width(1)
        c.move_to(left, y)
        c.line_to(right, y)
        c.stroke()
        c.set_source_rgba(*ink, .77)
        caption(c, 26, y, f'{value:,.0f}' + (' °C' if temperature else ''), 11)
    if stamps is not None:
        for x, stamp in time_ticks(w, stamps, capacity):
            caption(c, x, h-9, stamp, 11)
    else:
        ticks = min(4, capacity - 1)
        for index in range(ticks + 1):
            count = round((capacity-1) * (ticks-index) / ticks)
            caption(c, left + index * (right-left)/ticks, h-9, f'-{count}' if count else 'Latest', 11)
    for chip, row in enumerate(data):
        hue, _ = colors(chip, dark)
        points = []
        for i, value in enumerate(row):
            if value is None:
                trace(c, points, bottom, hue, top)
                points = []
                continue
            x = left + (right-left) * (i+capacity-len(row)) / (capacity-1)
            y = bottom - (bottom-top) * (value-lo) / (hi-lo)
            points.append((x, y))
        trace(c, points, bottom, hue, top)
        if points:
            c.set_source_rgb(*hue)
            c.arc(*points[-1], 3.5, 0, 2*math.pi)
            c.fill()
    c.restore()
