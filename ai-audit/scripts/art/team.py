"""The 3D scene of the program: thirteen robots, the core and the cover. Runs inside Blender 5 (bpy, numpy). How to render: frontend/img/README.md."""
import bpy, bmesh, math, os, tempfile
import numpy as np
from mathutils import Vector, Matrix
S = bpy.context.scene
pi, sin, cos = math.pi, math.sin, math.cos
IDS = ['chief', 'ocr', 'cash', 'stock', 'foodcost', 'purchase', 'hr', 'sales', 'accounting', 'finance', 'fraud', 'qc', 'profit']
ACC = dict(chief='#f2b632', ocr='#2f9bff', cash='#f2b632', stock='#e98842', foodcost='#e5554f', purchase='#8f6bff', hr='#27b9c9', sales='#2f9bff', accounting='#8f6bff', finance='#2fc46a', fraud='#e5554f', qc='#27b9c9', profit='#2fc46a')
TILT = dict(chief=-.2, ocr=-.2, purchase=-.45, accounting=-.25, finance=-.15, fraud=-.2, qc=-.2)

def ease(k): k = max(0, min(1, k)); return k * k * (3 - 2 * k)
def ramp(u, a, b): return ease((u - a) / (b - a))
def lin(c): c = int(c, 16) / 255; return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
def rgb(x): x = x.lstrip('#'); return tuple(lin(x[i:i + 2]) for i in (0, 2, 4))

def mat(name, color, rough=.42, metal=0., glow=0., coat=0., alpha=1.):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if not m.node_tree: m.use_nodes = True
    i = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED').inputs
    c = (*rgb(color), 1)
    i['Base Color'].default_value = c; i['Roughness'].default_value = rough; i['Metallic'].default_value = metal
    i['Emission Color'].default_value = c; i['Emission Strength'].default_value = glow; i['Coat Weight'].default_value = coat; i['Alpha'].default_value = alpha
    return m

PRE = ''
def obj(name, data, m, loc=(0, 0, 0), parent=None, rot=(0, 0, 0)):
    name = PRE + name
    old = bpy.data.objects.get(name)
    if old: bpy.data.objects.remove(old, do_unlink=True)
    o = bpy.data.objects.new(name, data); S.collection.objects.link(o)
    if data is not None and m is not None: data.materials.clear(); data.materials.append(m)
    o.location = loc; o.rotation_euler = rot; o.parent = parent
    return o

def mesh(name, bm):
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    for p in me.polygons: p.use_smooth = True
    return me
def rbox(size, r, seg=5):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1)
    for v in bm.verts: v.co = Vector((v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]))
    bmesh.ops.bevel(bm, geom=bm.verts[:] + bm.edges[:], offset=min(r, min(size) * .499), segments=seg, profile=.5, affect='EDGES', clamp_overlap=True)
    return mesh('rbox', bm)
def lathe(prof, n=40):
    bm = bmesh.new(); rows = []
    for r, z in prof: rows.append([bm.verts.new((r * cos(2 * pi * i / n), r * sin(2 * pi * i / n), z)) for i in range(n)] if r > 1e-5 else [bm.verts.new((0, 0, z))])
    for a, b in zip(rows, rows[1:]):
        for i in range(n):
            q = [a[i % len(a)], a[(i + 1) % len(a)], b[(i + 1) % len(b)], b[i % len(b)]]; u = list(dict.fromkeys(q))
            if len(u) > 2: bm.faces.new(u)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return mesh('lathe', bm)
def ball(r, flat=1.): return lathe([(r * sin(pi * i / 18), -r * cos(pi * i / 18) * flat) for i in range(19)])
def rod(r, h, b=.03): return lathe([(0, 0), (r - b, 0), (r - b * .3, b * .3), (r, b), (r, h - b), (r - b * .3, h - b * .3), (r - b, h), (0, h)])
def line(pts, r, cyc=False):
    c = bpy.data.curves.new('line', 'CURVE'); c.dimensions = '3D'; c.bevel_depth = r; c.bevel_resolution = 4; c.use_fill_caps = True
    s = c.splines.new('POLY'); s.points.add(len(pts) - 1); s.use_cyclic_u = cyc
    for p, q in zip(s.points, pts): p.co = (*q, 1)
    return c
def plate(pts, d):
    bm = bmesh.new(); f = bm.faces.new([bm.verts.new((x, 0, z)) for x, z in pts])
    e = bmesh.ops.extrude_face_region(bm, geom=[f]); bmesh.ops.translate(bm, vec=(0, d, 0), verts=[v for v in e['geom'] if isinstance(v, bmesh.types.BMVert)])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bmesh.ops.bevel(bm, geom=bm.edges[:], offset=.03, segments=3, profile=.5, affect='EDGES')
    me = mesh('plate', bm)
    for p in me.polygons: p.use_smooth = False
    return me
G = lambda n: bpy.data.objects[PRE + n]

def build(only=None, light=True):
    W = mat('white', '#e9eff6', .32, coat=.5); D = mat('dark', '#2a3440', .5); V = mat('visor', '#05090e', .08, coat=1); mat(PRE + 'eye', '#5cc8ff', .5, glow=7); mat(PRE + 'accent', '#2f9bff', .35, coat=.6)
    A, E = bpy.data.materials[PRE + 'accent'], bpy.data.materials[PRE + 'eye']
    st = obj('STAGE', None, None, rot=(0, 0, .26)); ro = obj('ROOT', None, None, parent=st); hd = obj('HEAD', None, None, (0, 0, 1.12), ro)
    obj('body', lathe([(0, .02), (.3, .05), (.5, .2), (.6, .45), (.6, .7), (.5, .93), (.3, 1.04), (0, 1.06)]), W, parent=ro)
    obj('belt', lathe([(.585, .36), (.63, .38), (.63, .47), (.61, .49)]), A, parent=ro); obj('neck', rod(.24, .2), D, (0, 0, .98), ro)
    obj('skull', rbox((1.86, 1.42, 1.3), .52, 8), W, (0, 0, .68), hd); obj('frame', rbox((1.6, .3, 1.02), .15, 5), D, (0, -.62, .68), hd); obj('visor', rbox((1.48, .3, .9), .15, 6), V, (0, -.67, .68), hd)
    for k, x in (('L', -1), ('R', 1)):
        obj('ear' + k, rod(.3, .2, .06), A, (x * .9, 0, .68), hd, (0, x * pi / 2, 0)); obj('eye' + k, rbox((.2, .08, .36), .1, 5), E, (x * .33, -.83, .7), hd)
        obj('joy' + k, line([(.2 * cos(pi * i / 10), 0, .2 * sin(pi * i / 10)) for i in range(11)], .05), E, (x * .33, -.84, .62), hd)
        obj('arm' + k, rod(.1, 1, .001), D, parent=ro); obj('hand' + k, ball(.2), W, parent=ro); obj('sh' + k, ball(.18), A, parent=ro)
    obj('rod', rod(.035, .3), D, (0, 0, 1.3), hd); obj('bulb', ball(.12), E, (0, 0, 1.66), hd)
    # tools
    P = mat('paper', '#f4f7fb', .7); I = mat('ink', '#93a5b8', .7); B = mat('board', '#2b5fa8', .5); GR = mat('green', '#25b25c', .4, glow=.35); Y = mat('gold', '#ffc53d', .28, .85); BL = mat('blue', '#2f8dff', .4); OR = mat('orange', '#f08a3c', .5); RD = mat('red', '#e5483f', .45); CB = mat('carton', '#cf9355', .8); TP = mat('tape', '#f3dcb4', .7); GL = mat('beam', '#1f9dff', .5, glow=2.4); SC = mat('screen', '#0c1a2a', .25, coat=.6); MT = mat('metal', '#b9c6d2', .3, .8); LN = mat('lens', '#8fd2ff', .05, alpha=.3, glow=.25); HOT = mat('hot', '#ffd35a', .5, glow=2.5)
    def prop(i, z=.62): return obj('P_' + i, None, None, (0, -1.02, z), st, (TILT.get(i, 0), 0, 0))
    def text(i, p, x, w, zs, y=-.05):
        for n, z in enumerate(zs): obj(f'{i}_ln{n}', rbox((w if n % 3 != 2 else w * .7, .03, .055), .014, 2), I, (x - (0 if n % 3 != 2 else w * .15), y, z), p)
    def coins(i, p, x, n, tag, z=-.6):
        for k in range(n): obj(f'{i}_{tag}{k}', rod(.33, .13, .04), Y, (x + .025 * sin(k * 2.4), .02 * cos(k * 3), z + k * .135), p)
    tick = [(-.13, 0, .02), (-.03, 0, -.1), (.16, 0, .15)]
    p = prop('chief'); obj('chief_board', rbox((1.3, .1, 1.36), .1), B, parent=p); obj('chief_paper', rbox((1.08, .04, 1.1), .02, 2), P, (0, -.07, -.06), p); obj('chief_clip', rbox((.5, .12, .16), .05), MT, (0, -.09, .6), p)
    text('chief', p, .17, .5, [.26, -.06, -.38], -.1)
    for k, z in enumerate((.26, -.06, -.38)): obj(f'chief_t{k}', line(tick, .04), GR, (-.32, -.12, z), p)
    p = prop('ocr'); obj('ocr_paper', rbox((1.15, .05, 1.36), .02, 2), P, parent=p); text('ocr', p, 0, .82, [.46, .26, .06, -.14, -.34, -.52]); obj('ocr_beam', rbox((1.42, .1, .09), .045), GL, (0, -.1, 0), p)
    p = prop('cash'); coins('cash', p, -.4, 5, 'a'); coins('cash', p, .4, 3, 'b'); obj('cash_drop', rod(.33, .13, .04), Y, (.4, 0, .5), p)
    p = prop('stock'); obj('stock_box', rbox((1.05, .8, .84), .04, 3), CB, (0, -.14, -.05), p); q = G('stock_box'); obj('stock_tape', rbox((.24, .82, .86), .03, 2), TP, parent=q); obj('stock_mark', rbox((.26, .02, .2), .01, 1), RD, (.32, -.41, -.2), q)
    p = prop('foodcost'); obj('fc_base', rod(.34, .1), MT, (0, 0, -.6), p); obj('fc_pole', rod(.05, 1.12), MT, (0, 0, -.55), p); q = obj('fc_beam', None, None, (0, 0, .5), p); obj('fc_bar', rbox((1.5, .09, .09), .04), MT, parent=q); obj('fc_knob', ball(.1), Y, (0, 0, 0), q)
    for k, x in (('L', -.68), ('R', .68)):
        w = obj('fc_pan' + k, None, None, (x, 0, 0), p); obj('fc_dish' + k, lathe([(0, -.62), (.2, -.6), (.34, -.5), (.36, -.46), (.33, -.47), (.19, -.55), (0, -.57)]), MT, parent=w)
        for n, a in enumerate((.3, 2.4, 4.5)): obj(f'fc_s{k}{n}', line([(0, 0, 0), (.33 * cos(a), .33 * sin(a), -.47)], .013), MT, parent=w)
    obj('fc_tom', ball(.22, .88), RD, (0, 0, -.36), G('fc_panL')); obj('fc_leaf', lathe([(0, .05), (.04, .02), (.13, -.01), (0, 0)], 5), GR, (0, 0, -.17), G('fc_panL')); obj('fc_c0', rod(.2, .09, .03), Y, (0, 0, -.55), G('fc_panR')); obj('fc_c1', rod(.2, .09, .03), Y, (0, 0, -.45), G('fc_panR'))
    p = prop('purchase', .45); obj('pu_paper', rbox((1.25, .05, 1.3), .02, 2), P, parent=p); text('pu', p, -.12, .75, [.46, .28, .1], -.05); obj('pu_mark', line([(.2 * cos(2 * pi * i / 24), 0, .2 * sin(2 * pi * i / 24)) for i in range(24)], .035, True), RD, (.22, -.05, -.3), p)
    q = obj('pu_stamp', None, None, (.22, -.2, -.3), p, (pi / 2, 0, 0)); obj('pu_foot', rod(.27, .12), RD, parent=q); obj('pu_grip', lathe([(0, .1), (.1, .11), (.08, .28), (.17, .44), (.17, .55), (.08, .64), (0, .65)]), OR, parent=q)
    p = prop('hr')
    for k, x, m in (('a', -.36, BL), ('b', .36, OR)):
        q = obj('hr_' + k, None, None, (x, 0, -.6), p); obj('hr_b' + k, lathe([(0, 0), (.27, .02), (.31, .1), (.3, .3), (.2, .48), (.09, .56), (0, .57)]), m, parent=q); obj('hr_h' + k, ball(.215), mat('skin' + k, '#ffd9b0' if k == 'a' else '#c98f63', .55), (0, 0, .74), q)
    p = prop('sales'); obj('sa_base', rbox((1.45, .5, .1), .04, 3), SC, (0, 0, -.62), p)
    for k, (x, m) in enumerate(((-.44, BL), (0, BL), (.44, GR))):
        me = rbox((.34, .34, 1), .05, 3); me.transform(Matrix.Translation((0, 0, .5))); obj(f'sa_b{k}', me, m, (x, 0, -.57), p)
    p = prop('accounting'); obj('ac_body', rbox((1.06, .18, 1.36), .12), mat('calc', '#33475d', .45, coat=.4), parent=p); obj('ac_disp', rbox((.82, .05, .26), .03, 3), mat('lcd', '#a9f0c4', .4, glow=.7), (0, -.09, .43), p)
    for r in range(3):
        for c in range(3): obj(f'ac_k{r}{c}', rbox((.22, .1, .2), .05, 3), OR if (r, c) == (2, 2) else P, (-.29 + c * .29, -.11, .1 - r * .27), p)
    obj('ac_hot', rbox((.25, .1, .23), .05, 3), HOT, (0, -.13, 0), p)
    p = prop('finance'); obj('fi_panel', rbox((1.5, .12, 1.16), .1), SC, parent=p); obj('fi_rim', rbox((1.58, .1, 1.24), .1), MT, (0, .04, 0), p)
    for k, z in enumerate((-.3, 0, .3)): obj(f'fi_g{k}', rbox((1.26, .02, .018), .005, 1), D, (0, -.065, z), p)
    FI = [(-.58, -.36), (-.3, -.08), (-.08, -.2), (.2, .16), (.36, .06), (.6, .4)]; obj('fi_line', line([(x, 0, z) for x, z in FI], .042), mat('graph', '#3ae583', .4, glow=2.2), (0, -.09, 0), p); obj('fi_dot', ball(.09), GL, (0, -.1, 0), p)
    p = prop('fraud'); obj('fr_paper', rbox((1.15, .05, 1.36), .02, 2), P, parent=p); text('fr', p, 0, .82, [.46, .26, .06, -.14, -.34, -.52]); obj('fr_bad', rbox((.34, .035, .07), .014, 2), RD, (.2, -.055, .06), p)
    q = obj('fr_glass', None, None, (0, -.24, 0), p); obj('fr_rim', line([(.31 * cos(2 * pi * i / 40), 0, .31 * sin(2 * pi * i / 40)) for i in range(40)], .055, True), Y, parent=q); obj('fr_lens', rod(.3, .03, .01), LN, (0, .015, 0), q, (pi / 2, 0, 0)); obj('fr_grip', line([(.24, 0, -.24), (.52, 0, -.52)], .075), OR, parent=q)
    p = prop('qc')
    for k, x in (('a', -.36), ('b', .36)):
        q = obj('qc_' + k, rbox((.72, .05, 1.1), .02, 2), P, (x, 0, 0), p, (0, x * .28, 0)); text('qc' + k, q, 0, .46, [.34, .16, -.02, -.2])
    obj('qc_ok', line([(-.4, 0, -.02), (-.12, 0, -.32), (.46, 0, .36)], .1), GR, (0, -.2, -.08), p)
    p = prop('profit'); coins('pr', p, -.5, 4, 'a'); coins('pr', p, .5, 2, 'b'); obj('pr_up', plate([(-.13, -.45), (.13, -.45), (.13, .08), (.36, .08), (0, .5), (-.36, .08), (-.13, .08)], .2), GR, (0, -.1, 0), p)
    if only:
        for o in list(S.objects):
            r = o
            while r.parent and not r.name.startswith(PRE + 'P_'): r = r.parent
            if o.name.startswith(PRE) and r.name.startswith(PRE + 'P_') and r.name != PRE + 'P_' + only: o['drop'] = 1
        for o in [x for x in S.objects if x.get('drop')]: bpy.data.objects.remove(o, do_unlink=True)
    if light: studio()

def studio(ortho=3.62, z=1.42, up=.17):
    for n, e, col, rot, ang in (('LGT_key', 3.1, '#fff4e6', (.75, -.5, 0), .35), ('LGT_rim', 3.6, '#5fa8ff', (-1.05, .75, 0), .2), ('LGT_fill', .7, '#cfe4ff', (.9, .8, 0), .8)):
        d = bpy.data.lights.get(n) or bpy.data.lights.new(n, 'SUN'); d.energy = e; d.color = rgb(col); d.angle = ang; o = bpy.data.objects.get(n) or obj(n, d, None); o.rotation_euler = rot
    w = S.world or bpy.data.worlds.new('W'); S.world = w
    if not w.node_tree: w.use_nodes = True
    b = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND'); b.inputs[0].default_value = (*rgb('#8fa9c6'), 1); b.inputs[1].default_value = .55
    c = bpy.data.cameras.get('CAM_main') or bpy.data.cameras.new('CAM_main'); c.type = 'ORTHO'; c.ortho_scale = ortho
    o = bpy.data.objects.get('CAM_main') or obj('CAM_main', c, None); o.location = (0, -12 * cos(up), z + 12 * sin(up)); o.rotation_euler = (pi / 2 - up, 0, 0); S.camera = o
    r = S.render; r.engine = 'CYCLES'; S.cycles.samples = 20; S.cycles.use_denoising = True; S.cycles.max_bounces = 5; r.film_transparent = True; r.use_persistent_data = True; r.resolution_percentage = 100
    S.view_settings.view_transform = 'Khronos PBR Neutral'; r.image_settings.media_type = 'IMAGE'; r.image_settings.file_format = 'PNG'; r.image_settings.color_mode = 'RGBA'; r.image_settings.color_depth = '8'

def arm(k, to):
    a = Vector((-.6 if k == 'L' else .6, -.05, .82)); b = Vector(to); d = b - a; G('hand' + k).location = b; G('sh' + k).location = a
    o = G('arm' + k); o.rotation_mode = 'QUATERNION'; o.location = a; o.rotation_quaternion = d.to_track_quat('Z', 'Y'); o.scale = (1, 1, max(.05, d.length))
def eyes(kind='open', lid=1.):
    for k in 'LR': G('eye' + k).hide_render = kind == 'joy'; G('joy' + k).hide_render = kind != 'joy'; G('eye' + k).scale = (1, 1, max(.08, lid))
    col, s = {'warn': ('#ff9d0a', 2.2), 'bad': ('#ff2b2b', 2.6), 'joy': ('#22d46c', 1.7)}.get(kind, ('#2fa8ff', 2.4)); mat(PRE + 'eye', col, .5, glow=s)
def show(i):
    for o in S.objects:
        r = o
        while r.parent and not r.name.startswith(PRE + 'P_'): r = r.parent
        if r.name.startswith(PRE + 'P_'): o.hide_render = r.name != PRE + 'P_' + i
    mat(PRE + 'accent', ACC[i], .35, coat=.6)
def spot(i, x, y, z): # a point of the tool in the space of the robot
    p = G('P_' + i); return Matrix.Translation(p.location) @ p.rotation_euler.to_matrix().to_4x4() @ Vector((x, y, z))
def path(pts, k):
    seg = [math.dist(a, b) for a, b in zip(pts, pts[1:])]; d = k * sum(seg)
    for (a, b), n in zip(zip(pts, pts[1:]), seg):
        if d <= n: return a[0] + (b[0] - a[0]) * d / n, a[1] + (b[1] - a[1]) * d / n
        d -= n
    return pts[-1]

GRIP = dict(chief=.72, ocr=.66, cash=.86, stock=.6, foodcost=.98, purchase=.7, hr=.9, sales=.86, accounting=.62, finance=.84, fraud=.66, qc=.82, profit=.95)
def tool(i, u):
    """The work of the agent at the moment u of the loop, 0..1. Gives the places of the hands that move."""
    if i == 'chief':
        done = 1 - ramp(u, .92, 1); now = 0
        for k, t in enumerate((.1, .38, .66)): v = ramp(u, t, t + .1) * done; G(f'chief_t{k}').scale = (max(.001, v),) * 3; now = k if u > t - .14 else now
        return {'R': spot(i, -.05 + .1 * sin(u * 12 * pi) * .5, -.3, (.26, -.06, -.38)[now])}
    if i == 'ocr': G('ocr_beam').location.z = .54 * cos(2 * pi * u); return {}
    if i == 'cash': k = ramp(u, .1, .42) if u < .5 else 1; G('cash_drop').location = (.4, 0, -.195 + (1 - k * k) * .62) ; G('cash_drop').scale = (1 - ramp(u, .9, .99) + 1e-3,) * 3; return {'R': spot(i, .78, -.12, .5 - .22 * ramp(u, .1, .25) + .22 * ramp(u, .55, .9))}
    if i == 'stock': z = .24 * (1 - cos(2 * pi * u)) / 2 - .06; G('stock_box').location.z = -.05 + z; G('stock_box').rotation_euler = (0, .07 * sin(4 * pi * u), 0); return {'L': spot(i, -.62, -.2, -.1 + z), 'R': spot(i, .62, -.2, -.1 + z)}
    if i == 'foodcost':
        a = .2 * sin(2 * pi * u); G('fc_beam').rotation_euler = (0, a, 0)
        for k, x in (('L', -.68), ('R', .68)): G('fc_pan' + k).location = (x * cos(a), 0, .5 - x * sin(a))
        return {}
    if i == 'purchase':
        k = ramp(u, .12, .34) - ramp(u, .46, .8); G('pu_stamp').location = (.22 + .12 * (1 - k), -.06 - .62 * (1 - k), -.3 + .12 * (1 - k)); G('pu_mark').scale = (1, 1, 1) if .34 < u < .95 else (1e-3,) * 3
        q = G('pu_stamp').location; return {'R': spot(i, q.x, q.y - .5, q.z)}
    if i == 'hr': G('hr_a').location.z = -.6 + .2 * abs(sin(2 * pi * u)); G('hr_b').location.z = -.6 + .2 * abs(cos(2 * pi * u)); return {}
    if i == 'sales':
        for k, h in enumerate((.5, .78, 1.08)): G(f'sa_b{k}').scale = (1, 1, h * (.72 + .28 * cos(2 * pi * (u - k * .16))))
        return {}
    if i == 'accounting': n = int(u * 6) % 6; r, c = ((0, 0), (1, 2), (0, 1), (2, 0), (1, 1), (2, 2))[n]; down = sin(pi * (u * 6 % 1)); G('ac_hot').location = (-.29 + c * .29, -.13, .1 - r * .27); G('ac_hot').scale = (1, 1, 1) if down > .45 else (1e-3,) * 3; return {'R': spot(i, -.2 + c * .29, -.5 + .2 * down, .02 - r * .27)}
    if i == 'finance': k = ramp(u, .02, .7); G('fi_line').data.bevel_factor_end = max(.02, k); x, z = path(FI, k); G('fi_dot').location = (x, -.1, z); G('fi_dot').scale = (1 + .5 * max(0, sin(2 * pi * u * 3)) * (k > .99),) * 3; return {}
    if i == 'fraud': G('fr_glass').location = (-.02 + .22 * cos(2 * pi * u), -.24, .06 + .28 * sin(2 * pi * u)); q = G('fr_glass').location; return {'R': spot(i, q.x + .5, q.y - .05, q.z - .5)}
    if i == 'qc': k = ramp(u, .15, .45) * (1 - ramp(u, .9, 1)); G('qc_ok').data.bevel_factor_end = max(.02, k); G('qc_ok').scale = (1 + .16 * sin(pi * ramp(u, .42, .7)),) * 3 if k > .03 else (1e-3,) * 3; return {}
    if i == 'profit': G('pr_up').location.z = -.02 + .2 * sin(2 * pi * u); G('pr_up').rotation_euler = (0, 0, .3 * sin(2 * pi * u + 1)); return {}
FI = [(-.58, -.36), (-.3, -.08), (-.08, -.2), (.2, .16), (.36, .06), (.6, .4)]
REST = dict(chief=.85, ocr=.12, cash=.7, purchase=.4, sales=.18, finance=.85, qc=.7, accounting=0, foodcost=.08)
def pose(i, row, k):
    """row: idle (a look around), work (a loop), done (joy, then the last frame stays), warn, bad."""
    yaw = pitch = roll = up = 0.; lid = 1.; kind = 'open'; G('ROOT').location.z = 0
    if row == 'work': u = k; hands = tool(i, u); yaw = .13 * sin(2 * pi * u); pitch = .17 + .03 * sin(4 * pi * u); up = .035 * sin(4 * pi * u); lid = .75
    else:
        hands = tool(i, REST.get(i, .25))
        if row == 'idle': yaw = .34 * sin(2 * pi * k); roll = .05 * sin(2 * pi * k); lid = 1 - .92 * max(0, 1 - abs(k - .5) / .07)
        if row == 'done': kind = 'joy' if k > .12 else 'open'; j = sin(pi * min(1, k / .75)); up = .2 * j; roll = .12 * sin(3 * pi * k) * (1 - k); hands = {**hands, 'L': (-1.12, -.3, .7 + 1.25 * j), 'R': (1.12, -.3, .7 + 1.25 * j)} if .1 < k < .7 else hands
        if row in ('warn', 'bad'): kind = row; pitch = .1 if row == 'bad' else 0; roll = .1 if row == 'warn' else 0
    G('ROOT').location.z = up; G('HEAD').rotation_euler = (pitch, roll, yaw); eyes(kind, lid); g = GRIP[i]
    for h, x in (('L', -g), ('R', g)): arm(h, hands.get(h) or spot(i, x, -.04, -.05))

def shot(size, path_=None):
    f = path_ or os.path.join(tempfile.gettempdir(), 'f.png'); r = S.render; r.resolution_x, r.resolution_y = size if isinstance(size, tuple) else (size, size); r.filepath = f; bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(f, check_existing=False); w, h = im.size; a = np.empty(w * h * 4, np.float32); im.pixels.foreach_get(a); bpy.data.images.remove(im); return a.reshape(h, w, 4)[::-1]
def save(a, path_):
    h, w = a.shape[:2]; im = bpy.data.images.new('out', w, h, alpha=True); im.pixels.foreach_set(np.ascontiguousarray(a[::-1], np.float32).ravel()); im.filepath_raw = path_; im.file_format = 'PNG'; im.save(); bpy.data.images.remove(im)
FRAMES = [('idle', k / 12) for k in range(12)] + [('work', k / 24) for k in range(24)] + [('done', k / 9) for k in range(10)] + [('warn', 0), ('bad', 0)]
def sheet(i, size=144, cols=12):
    show(i); out = np.zeros((size * (len(FRAMES) // cols), size * cols, 4), np.float32)
    for n, (row, k) in enumerate(FRAMES): pose(i, row, k); y, x = divmod(n, cols); out[y * size:(y + 1) * size, x * size:(x + 1) * size] = shot(size)
    return out

# ---------- the core: plasma in a sphere, two orbits ----------
def plasma():
    m = bpy.data.materials.get('plasma') or bpy.data.materials.new('plasma')
    if not m.node_tree: m.use_nodes = True
    t = m.node_tree; t.nodes.clear(); N = t.nodes.new; L = t.links.new
    out, add_, glossy, em, geo, noise, ramp_, fres, mul, tc = N('ShaderNodeOutputMaterial'), N('ShaderNodeAddShader'), N('ShaderNodeBsdfPrincipled'), N('ShaderNodeEmission'), N('ShaderNodeLayerWeight'), N('ShaderNodeTexNoise'), N('ShaderNodeValToRGB'), N('ShaderNodeValToRGB'), N('ShaderNodeMixRGB'), N('ShaderNodeTexCoord')
    noise.name = 'flow'; noise.noise_dimensions = '4D'; noise.inputs['Scale'].default_value = 1.15; noise.inputs['Detail'].default_value = 5; noise.inputs['Roughness'].default_value = .58; noise.inputs['Distortion'].default_value = 1.5
    e = ramp_.color_ramp.elements; e[0].position = .36; e[0].color = (*rgb('#06162b'), 1); e[1].position = .72; e[1].color = (*rgb('#b9e4ff'), 1); x = e.new(.5); x.color = (*rgb('#0d4a9c'), 1); x = e.new(.585); x.color = (*rgb('#2f95ff'), 1)
    f = fres.color_ramp.elements; f[0].position = .08; f[0].color = (.34, .36, .42, 1); f[1].position = .8; f[1].color = (2.2, 2.3, 2.5, 1)
    mul.blend_type = 'MULTIPLY'; mul.inputs[0].default_value = 1; geo.inputs[0].default_value = .5
    i = glossy.inputs; i['Base Color'].default_value = (*rgb('#07182e'), 1); i['Roughness'].default_value = .5; i['Specular IOR Level'].default_value = .2; em.inputs['Strength'].default_value = 1.15
    L(tc.outputs['Object'], noise.inputs['Vector']); L(noise.outputs[0], ramp_.inputs[0]); L(geo.outputs['Facing'], fres.inputs[0]); L(ramp_.outputs[0], mul.inputs[1]); L(fres.outputs[0], mul.inputs[2]); L(mul.outputs[0], em.inputs[0]); L(em.outputs[0], add_.inputs[0]); L(glossy.outputs[0], add_.inputs[1]); L(add_.outputs[0], out.inputs[0])
    return m
RINGS = ((1.42, .02, (.4, .52, 0), 3, .055, '#4aa6ff', 1.05), (1.62, .014, (.3, -.62, 0), 4, .045, '#ffc02e', 1.))
def core(loc=(0, 0, 0), size=1.):
    c = obj('CORE', None, None, loc); c.scale = (size,) * 3; obj('core_ball', ball(1.), plasma(), parent=c)
    for k, (R, t, rot, n, b, col, g) in enumerate(RINGS):
        q = obj(f'core_ring{k}', None, None, (0, 0, 0), c, rot); m = mat(f'orbit{k}', col, .4, glow=g)
        obj(f'core_wire{k}', line([(R * cos(2 * pi * i / 90), R * sin(2 * pi * i / 90), 0) for i in range(90)], t, True), m, parent=q); w = obj(f'core_spin{k}', None, None, parent=q)
        for j in range(n): obj(f'core_node{k}{j}', ball(b * 1.6), m, (R * cos(2 * pi * j / n), R * sin(2 * pi * j / n), 0), w)
def flow(k):
    """One loop of the core, k from 0 to 1: every part comes back to its own picture."""
    bpy.data.materials['plasma'].node_tree.nodes['flow'].inputs['W'].default_value = 3 + .55 * sin(2 * pi * k); G('core_ball').rotation_euler = (.22 * sin(2 * pi * k), .12 * cos(2 * pi * k), .5 * sin(2 * pi * k + .8))
    for j, r in enumerate(RINGS): G(f'core_spin{j}').rotation_euler = (0, 0, (1, -1)[j] * 2 * pi * k / r[3])
def clean():
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
def core_scene():
    clean(); core(); studio(3.5, 0, .0); S.cycles.samples = 40; bpy.data.lights['LGT_key'].energy = 1.6; bpy.data.lights['LGT_rim'].energy = 2.2

# ---------- the cover: the whole team at work around the core ----------
SIDE = ['ocr', 'accounting', 'stock', 'foodcost', 'purchase', 'hr'], ['finance', 'sales', 'cash', 'fraud', 'qc', 'profit']
def paper_(name, m, w, h): return obj(name, rbox((w, .05, h), .02, 2), m)
def bez(a, b, c, d, t): q = 1 - t; return Vector(a) * q ** 3 + Vector(b) * 3 * q * q * t + Vector(c) * 3 * q * t * t + Vector(d) * t ** 3
CX, NP = (0, 3.4, 5.85), 9
def cover():
    global PRE
    clean(); PLACES = {'chief': (0, -1.7, 0, 0)}
    for s_, ids in zip((-1, 1), SIDE):
        for n, i in enumerate(ids): PLACES[i] = (s_ * (2.5 + n * 1.36), (-.9 if n % 2 == 0 else 2.2) - n * .16, 0 if n % 2 == 0 else 1.7, s_ * (-.14 - n * .045))
    for i, (x, y, z, a) in PLACES.items():
        PRE = i + '|'; build(i, False); show(i); G('STAGE').location = (x, y, z + .06); G('STAGE').rotation_euler = (0, 0, a + (.26 if i == 'chief' else 0))
    PRE = ''; core(CX, 1.6); studio()
    prof = [(-24, 0), (7, 0)] + [(7 + 9 * sin(pi * i / 24), 9 - 9 * cos(pi * i / 24)) for i in range(1, 13)] + [(16, 40)]
    bm = bmesh.new(); vs = [[bm.verts.new((x, y, z)) for y, z in prof] for x in (-60, 60)]
    for j in range(len(prof) - 1): bm.faces.new((vs[0][j], vs[1][j], vs[1][j + 1], vs[0][j + 1]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); F = mat('floor', '#10171e', .3, coat=.25); obj('ENV_floor', mesh('cyc', bm), F)
    for s_ in (-1, 1): obj(f'ENV_step{s_}', rbox((9.2, 2.6, 1.7), .14, 4), mat('step', '#1b2834', .35, coat=.3), (s_ * 7.1, 1.9, .84))
    b = next(n for n in S.world.node_tree.nodes if n.type == 'BACKGROUND'); b.inputs[0].default_value = (*rgb('#3b5b7d'), 1); b.inputs[1].default_value = .32
    for n, e in (('LGT_key', 2.9), ('LGT_rim', 2.6), ('LGT_fill', .3)): bpy.data.lights[n].energy = e; bpy.data.objects[n].visible_glossy = False
    d = bpy.data.lights.new('LGT_core', 'POINT'); d.energy = 1500; d.color = rgb('#4aa6ff'); d.shadow_soft_size = 1.6; obj('LGT_core', d, None, (0, 1.6, 7.6)); bpy.data.objects['LGT_core'].visible_glossy = False
    d = bpy.data.lights.new('LGT_wall', 'POINT'); d.energy = 5200; d.color = rgb('#2f86f0'); d.shadow_soft_size = 2; obj('LGT_wall', d, None, (0, 9.5, 6.2)); bpy.data.objects['LGT_wall'].visible_glossy = False; bpy.data.objects['LGT_wall'].visible_camera = False
    P = mat('paper', '#f4f7fb', .7); I = mat('ink', '#93a5b8', .7); Y = mat('cardgold', '#ffc53d', .45, glow=.25)
    for n in range(NP):
        q = paper_(f'fly_{n}', P, .62, .8)
        for j in range(4): o = obj(f'fly_{n}l{j}', rbox((.4, .03, .04), .01, 1), I, (0, -.03, .24 - j * .15), q)
        paper_(f'card_{n}', Y, .7, .46)
    c = bpy.data.cameras['CAM_main']; c.type = 'PERSP'; c.lens = 33; c.sensor_width = 36; o = bpy.data.objects['CAM_main']; o.location = (0, -21.5, 5.2); o.rotation_euler = (pi / 2 - .07, 0, 0)
    S.render.film_transparent = False; S.cycles.samples = 14; S.cycles.max_bounces = 3
def cover_at(k):
    global PRE
    for n, i in enumerate(IDS):
        PRE = i + '|'; pose(i, 'work', (k * 2 + n * .137) % 1)
        G('ROOT').location.z += .03 * sin(2 * pi * (k + n * .3))
    PRE = ''; flow(k); G('CORE').location.z = CX[2] + .08 * sin(2 * pi * k)
    w = ramp(k, .75, 1)  # near the end of the loop every sheet takes the way of the one whose place it gets, so the film repeats without a jump
    for n in range(NP):
        t = (n + 2 * k) / NP % 1; ways = []
        for q in (n, (n + 2) % NP):
            m = (q * 7 % 5 - 2) * .35; turn = lambda y: Vector((.3 * sin(t * 9 + q), .5 * sin(t * 7 + q), y + .6 * sin(t * 6 + q)))
            ways.append((bez((-12.5, 2 + m, 5.4 + m), (-8, 1, 8 + m), (-4.5, 2.2, 7.6 + m * .5), (CX[0] - .9, CX[1], CX[2] + .2), t), turn(-.5), bez((CX[0] + .9, CX[1], CX[2] + .2), (4.5, 2.2, 7.6 + m * .5), (8, 1, 8 + m), (12.5, 2 + m, 5.4 + m), t), turn(.5)))
        fa, fr, ca, cr = (x.lerp(y, w) for x, y in zip(*ways))
        o = G(f'fly_{n}'); o.location = fa; o.rotation_euler = fr; o.scale = (min(1, (1 - t) * 6),) * 3
        o = G(f'card_{n}'); o.location = ca; o.rotation_euler = cr; o.scale = (min(1, t * 6),) * 3
