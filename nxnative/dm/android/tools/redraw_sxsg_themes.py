#!/usr/bin/env python3
"""Redraw the SXSG touch pad atlases while preserving the game's source geometry."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import math, shutil

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / 'nxnative/dm/android/themes/ergo/theme.tsv'
OUT = ROOT / 'nxnative/dm/android/themes/sxsg'
FONT_PATHS = ['/system/fonts/Roboto-Bold.ttf', '/system/fonts/NotoSans-Bold.ttf', '/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf']
FONT_PATH = next((p for p in FONT_PATHS if Path(p).exists()), None)

PALETTES = {
    'sonic': {'edge':(78,190,255), 'hot':(22,148,255), 'bright':(210,244,255), 'dark':(11,32,57), 'face':(17,56,91)},
    'shadow':{'edge':(255,70,91), 'hot':(224,38,63), 'bright':(255,224,225), 'dark':(32,20,29), 'face':(65,26,39)},
}

def rgba(c, a): return (*c, a)
def font(size):
    try: return ImageFont.truetype(FONT_PATH, max(8, int(size))) if FONT_PATH else ImageFont.load_default()
    except OSError: return ImageFont.load_default()

def rounded(draw, box, radius, fill, outline, width):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)

def octagon(cx, cy, rx, ry, cut=.26, rotate=0):
    pts=[]
    for i in range(8):
        ang=math.radians(rotate+i*45)
        pts.append((cx+math.cos(ang)*rx,cy+math.sin(ang)*ry))
    return pts

def shape_fill(draw, character, box, fill, outline, width):
    x0,y0,x1,y1=box; cx=(x0+x1)/2; cy=(y0+y1)/2
    if character=='shadow':
        rx,ry=(x1-x0)/2,(y1-y0)/2
        pts=octagon(cx,cy,rx,ry,rotate=22.5)
        draw.polygon(pts,fill=outline)
        if rx>width and ry>width:
            draw.polygon(octagon(cx,cy,rx-width,ry-width,rotate=22.5),fill=fill)
    else:
        draw.ellipse(box,fill=fill,outline=outline,width=width)

def facet_emblem(d, cx, cy, r, color, bright, classic):
    """A compact Chaos motif that survives the phone-sized button scale."""
    if classic:
        p=[(cx,cy-r*.64),(cx+r*.24,cy-r*.25),(cx+r*.64,cy),(cx+r*.24,cy+r*.25),
           (cx,cy+r*.64),(cx-r*.24,cy+r*.25),(cx-r*.64,cy),(cx-r*.24,cy-r*.25)]
        d.polygon(p, fill=color)
        d.polygon([(cx,cy-r*.27),(cx+r*.13,cy),(cx,cy+r*.27),(cx-r*.13,cy)], fill=bright)
        for sx,sy in ((-1,-1),(1,-1),(-1,1),(1,1)):
            d.line((cx+sx*r*.31,cy+sy*r*.31,cx+sx*r*.53,cy+sy*r*.53),fill=bright,width=max(1,int(r*.09)))
    else:
        d.polygon([(cx+r*.58,cy-r*.62),(cx+r*.12,cy+r*.10),(cx-r*.03,cy-r*.02),
                   (cx-r*.59,cy+r*.62),(cx-r*.25,cy-r*.10),(cx-r*.35,cy-r*.48)],fill=color)
        d.line((cx-r*.48,cy+r*.56,cx+r*.54,cy-r*.57),fill=bright,width=max(1,int(r*.09)))

def action_for(character,ctl,scheme='standard'):
    if scheme == 'classic' and ctl == 'y': return 'BOOST'
    if character=='sonic': return {'a':'CROUCH','b':'JUMP','x':'SKILL','y':'JUMP'}.get(ctl,'')
    return {'a':'CROUCH','b':'JUMP','x':'SPEAR','y':'HOMING'}.get(ctl,'')

def draw_action_icon(d, character, ctl, cx, cy, size, pal, color, scheme='standard'):
    r=size*.42; w=max(2,int(size*.10)); label=action_for(character,ctl,scheme)
    if scheme == 'classic':
        # Crisp arcade glyphs distinguish Classic from Standard's modern pictograms.
        if label == 'BOOST':
            d.polygon([(cx-r*.10,cy-r*.82),(cx-r*.61,cy-r*.02),(cx-r*.16,cy-r*.02),(cx-r*.28,cy+r*.76),(cx+r*.60,cy-r*.27),(cx+r*.12,cy-r*.27),(cx+r*.28,cy-r*.82)],fill=color)
        elif label in ('JUMP', 'HOMING'):
            d.polygon([(cx,cy-r*.78),(cx-r*.58,cy-r*.08),(cx-r*.23,cy-r*.08),(cx-r*.23,cy+r*.54),(cx+r*.23,cy+r*.54),(cx+r*.23,cy-r*.08),(cx+r*.58,cy-r*.08)],fill=color)
            d.line((cx-r*.82,cy+r*.70,cx+r*.82,cy+r*.70),fill=rgba(pal['bright'],230),width=max(1,w//2))
        elif label == 'CROUCH':
            d.rectangle((cx-r*.55,cy-r*.30,cx+r*.55,cy+r*.36),outline=color,width=w)
            d.line((cx-r*.67,cy+r*.52,cx,cy+r*.52,cx+r*.67,cy+r*.52),fill=rgba(pal['bright'],230),width=max(1,w//2),joint='curve')
        elif label == 'SKILL':
            d.polygon([(cx,cy-r*.78),(cx+r*.20,cy-r*.20),(cx+r*.78,cy),(cx+r*.20,cy+r*.20),(cx,cy+r*.78),(cx-r*.20,cy+r*.20),(cx-r*.78,cy),(cx-r*.20,cy-r*.20)],fill=color)
            d.rectangle((cx-r*.13,cy-r*.13,cx+r*.13,cy+r*.13),fill=rgba(pal['bright'],245))
        elif label == 'SPEAR':
            d.polygon([(cx+r*.80,cy-r*.68),(cx+r*.36,cy+r*.18),(cx+r*.12,cy-r*.02),(cx-r*.72,cy+r*.58),(cx-r*.28,cy-r*.30),(cx-r*.50,cy-r*.64)],fill=color)
            d.line((cx-r*.68,cy+r*.70,cx+r*.62,cy-r*.68),fill=rgba(pal['bright'],230),width=max(1,w//2))
        return
    if label=='CROUCH':
        # Grounded down-chevron, deliberately distinct from the jump marker.
        d.line((cx-r*.7,cy-r*.10,cx,cy+r*.55,cx+r*.7,cy-r*.10),fill=color,width=w,joint='curve')
        d.line((cx-r*.7,cy+r*.58,cx+r*.7,cy+r*.58),fill=rgba(pal['bright'],210),width=max(1,w//2))
    elif label=='JUMP':
        d.polygon([(cx,cy-r*.72),(cx-r*.55,cy-r*.02),(cx-r*.20,cy-r*.02),(cx-r*.20,cy+r*.52),(cx+r*.20,cy+r*.52),(cx+r*.20,cy-r*.02),(cx+r*.55,cy-r*.02)],fill=color)
        d.arc((cx-r*.88,cy-r*.04,cx+r*.88,cy+r*.82),205,335,fill=rgba(pal['bright'],220),width=max(1,w//2))
        if character=='sonic':
            # Homing is the in-air continuation of jump in Sonic's Switch mapping.
            d.ellipse((cx+r*.36,cy-r*.60,cx+r*.66,cy-r*.30),outline=rgba(pal['bright'],235),width=max(1,w//2))
    elif label=='BOOST':
        d.polygon([(cx-r*.10,cy-r*.82),(cx-r*.61,cy-r*.02),(cx-r*.16,cy-r*.02),(cx-r*.28,cy+r*.76),(cx+r*.60,cy-r*.27),(cx+r*.12,cy-r*.27),(cx+r*.28,cy-r*.82)],fill=color)
        d.arc((cx-r*.88,cy-r*.88,cx+r*.88,cy+r*.88),205,335,fill=rgba(pal['bright'],220),width=max(1,w//2))
    elif label=='SKILL':
        pts=[]
        for i in range(8):
            ang=-math.pi/2+i*math.pi/4; rr=r*(1 if i%2==0 else .35)
            pts.append((cx+math.cos(ang)*rr,cy+math.sin(ang)*rr))
        d.polygon(pts,fill=color)
        d.ellipse((cx-r*.14,cy-r*.14,cx+r*.14,cy+r*.14),fill=rgba(pal['bright'],245))
    elif label=='SPEAR':
        pts=[(cx+r*.82,cy-r*.62),(cx+r*.48,cy+r*.68),(cx+r*.12,cy+r*.22),(cx-r*.74,cy+r*.55),(cx-r*.30,cy-r*.12),(cx-r*.46,cy-r*.55)]
        d.polygon(pts,fill=color)
        d.line((cx-r*.80,cy+r*.68,cx+r*.56,cy-r*.64),fill=rgba(pal['bright'],225),width=max(1,w//2))
    elif label=='HOMING':
        d.ellipse((cx-r*.56,cy-r*.56,cx+r*.56,cy+r*.56),outline=color,width=w)
        d.ellipse((cx-r*.18,cy-r*.18,cx+r*.18,cy+r*.18),fill=rgba(pal['bright'],245))
        for dx,dy in ((-1,0),(1,0),(0,-1),(0,1)):
            d.line((cx+dx*r*.68,cy+dy*r*.68,cx+dx*r*.96,cy+dy*r*.96),fill=rgba(pal['bright'],225),width=max(1,w//2))

def label_text(d,text,cx,cy,size,fill):
    f=font(max(8,int(size))); box=d.textbbox((0,0),text,font=f); tw=box[2]-box[0]; th=box[3]-box[1]
    d.text((cx-tw/2,cy-th/2-box[1]),text,font=f,fill=fill)

def make_sprite(w, h, ctl, part, state, direction, character, pal, scheme='standard', xbox=False):
    im=Image.new('RGBA',(w,h),(0,0,0,0)); d=ImageDraw.Draw(im)
    held=state=='held'; scale=min(w,h); cx=w/2; cy=h/2
    edge=pal['bright'] if held else pal['edge']; hot=pal['hot']; dark=pal['dark']; face=pal['face']
    alpha=236 if held else 205
    if ctl in ('a','b','x','y'):
        r=scale*.43; shape_fill(d,character,(cx-r,cy-r,cx+r,cy+r),rgba(face,alpha),rgba(edge,245),max(2,int(scale*.045)))
        if scheme == 'classic':
            # Ringed Sonic buttons and angular Chaos buttons are a different build, not a recolor.
            if character=='sonic':
                d.ellipse((cx-r*.82,cy-r*.82,cx+r*.82,cy+r*.82),outline=rgba((255,208,71),245),width=max(2,int(scale*.055)))
                d.ellipse((cx-r*.65,cy-r*.65,cx+r*.65,cy+r*.65),outline=rgba(edge,230),width=max(1,int(scale*.025)))
            else:
                inner=octagon(cx,cy,r*.80,r*.80,rotate=22.5); d.line(inner+[inner[0]],fill=rgba(hot,245),width=max(2,int(scale*.06)),joint='curve')
                inner=octagon(cx,cy,r*.68,r*.68,rotate=22.5); d.line(inner+[inner[0]],fill=rgba(pal['bright'],210),width=max(1,int(scale*.022)),joint='curve')
            for deg in (45,135,225,315):
                ang=math.radians(deg); bx=cx+math.cos(ang)*r*.88; by=cy+math.sin(ang)*r*.88
                d.ellipse((bx-scale*.025,by-scale*.025,bx+scale*.025,by+scale*.025),fill=rgba(pal['bright'],225))
        elif character=='sonic':
            d.arc((cx-r*.81,cy-r*.81,cx+r*.81,cy+r*.81),200,340,fill=rgba(hot,235),width=max(2,int(scale*.035)))
        else:
            inner=octagon(cx,cy,r*.77,r*.77,rotate=22.5)
            d.polygon(inner,fill=rgba(dark,215),outline=rgba(hot,225))
        if character == 'shadow':
            facet_emblem(d,cx,cy-scale*.02,scale*.24,rgba(hot,235),rgba(pal['bright'],245),scheme == 'classic')
        draw_action_icon(d,character,ctl,cx,cy-scale*.04,scale*.34,pal,rgba(pal['bright'] if held else edge,250),scheme)
        # Action is conveyed by a pictogram; keep only the A/B/X/Y hardware glyph.
        badge=scale*.145; bx=cx+r*.67; by=cy-r*.67
        d.ellipse((bx-badge,by-badge,bx+badge,by+badge),fill=rgba(hot,245),outline=rgba(pal['bright'],240),width=max(1,int(scale*.012)))
        badge_label = {'a': 'B', 'b': 'A', 'x': 'Y', 'y': 'X'}[ctl] if xbox else ctl.upper()
        label_text(d,badge_label,bx,by,scale*.17,rgba((255,255,255),255))
    elif ctl.startswith('stick'):
        r=scale*.44
        if part=='knob' or state=='knob':
            shape_fill(d,character,(cx-r,cy-r,cx+r,cy+r),rgba(face,235),rgba(edge,250),max(2,int(scale*.055)))
            if character=='sonic':
                ir=r*.68
                d.ellipse((cx-ir,cy-ir,cx+ir,cy+ir),outline=rgba(hot,220),width=max(2,int(scale*.035)))
                d.ellipse((cx-scale*.08,cy-scale*.08,cx+scale*.08,cy+scale*.08),fill=rgba(pal['bright'],235))
            else:
                inner=octagon(cx,cy,r*.68,r*.68,rotate=22.5)
                d.line(inner+[inner[0],inner[1]],fill=rgba(hot,220),width=max(2,int(scale*.03)),joint='curve')
                d.ellipse((cx-scale*.09,cy-scale*.09,cx+scale*.09,cy+scale*.09),fill=rgba(pal['bright'],235))
        else:
            shape_fill(d,character,(cx-r,cy-r,cx+r,cy+r),rgba(dark,95 if not held else 150),rgba(edge,220),max(2,int(scale*.035)))
            if character=='sonic':
                d.arc((cx-r*.80,cy-r*.80,cx+r*.80,cy+r*.80),195,335,fill=rgba(hot,235),width=max(2,int(scale*.035)))
                d.arc((cx-r*.80,cy-r*.80,cx+r*.80,cy+r*.80),15,155,fill=rgba(pal['bright'],190),width=max(1,int(scale*.018)))
            else:
                outer=octagon(cx,cy,r*.78,r*.78,rotate=22.5); inner=octagon(cx,cy,r*.59,r*.59,rotate=22.5)
                d.line(outer+[outer[0],outer[1]],fill=rgba(hot,235),width=max(2,int(scale*.035)),joint='curve')
                d.line(inner+[inner[0],inner[1]],fill=rgba(edge,190),width=max(1,int(scale*.018)),joint='curve')
                for deg in range(0,360,90):
                    ang=math.radians(deg); x=cx+math.cos(ang)*r*.94; y=cy+math.sin(ang)*r*.94
                    d.polygon([(x,y),(x-math.cos(ang)*scale*.09-math.sin(ang)*scale*.032,y-math.sin(ang)*scale*.09+math.cos(ang)*scale*.032),(x-math.cos(ang)*scale*.09+math.sin(ang)*scale*.032,y-math.sin(ang)*scale*.09-math.cos(ang)*scale*.032)],fill=rgba(hot,215))
    elif ctl=='dpad':
        pad=scale*.40; shape_fill(d,character,(cx-pad/2,cy-pad/2,cx+pad/2,cy+pad/2),rgba(dark,alpha),rgba(edge,235),max(2,int(scale*.03)))
        vectors={'up':(0,-1),'down':(0,1),'left':(-1,0),'right':(1,0)}; vx,vy=vectors.get(direction,(0,-1)); perp=(-vy,vx)
        tip=(cx+vx*scale*.30,cy+vy*scale*.30); base=(cx-vx*scale*.10,cy-vy*scale*.10); half=scale*.145
        pts=[tip,(base[0]+perp[0]*half,base[1]+perp[1]*half),(cx+vx*scale*.07,cy+vy*scale*.07),(base[0]-perp[0]*half,base[1]-perp[1]*half)]
        d.polygon(pts,fill=rgba(pal['bright'] if held else edge,250))
    elif ctl in ('zl','zr','l','r'):
        inset=scale*.055; box=(inset,inset,w-inset,h-inset)
        shape_fill(d,character,box,rgba(dark,alpha),rgba(edge,240),max(2,int(h*.08)))
        action={'zl':'DRIFT' if character=='sonic' else 'CHAOS','zr':'BOOST','l':'STEP','r':'STEP'}[ctl]
        shown = ('X' if xbox else 'Y') if (scheme == 'classic' and ctl == 'zr') else ({'zl': 'LT', 'l': 'LB', 'r': 'RB', 'zr': 'RT'}[ctl] if xbox else ctl.upper())
        if ctl in ('zl','zr'):
            d.line((w*.33,h*.32,w*.33,h*.68),fill=rgba(hot,200),width=max(2,int(h*.025)))
        label_text(d,shown,w*.20,h*.51,h*.30,rgba(pal['bright'],250))
        label_text(d,action,w*.61,h*.52,h*.19,rgba(pal['bright'],245))
        if ctl in ('l','r'):
            y=h*.52; x=w*.39; dx=1 if ctl=='r' else -1
            d.line((x-dx*h*.10,y,x+dx*h*.10,y),fill=rgba(hot,245),width=max(2,int(h*.045)))
            d.polygon([(x+dx*h*.12,y),(x+dx*h*.02,y-h*.07),(x+dx*h*.02,y+h*.07)],fill=rgba(hot,245))
    elif ctl=='menu':
        inset=scale*.08; shape_fill(d,character,(inset,inset,w-inset,h-inset),rgba(dark,alpha),rgba(edge,235),max(2,int(h*.075)))
        for j in range(3):
            y=h*(.36+j*.14); col=hot if (character=='shadow' and j==1) or (character=='sonic' and j==2) else pal['bright']
            d.line((w*.37,y,w*.63,y),fill=rgba(col,235),width=max(2,int(h*.045)))
    else:
        inset=scale*.12; box=(inset,inset,w-inset,h-inset)
        if character=='shadow': shape_fill(d,character,box,rgba(dark,alpha),rgba(edge,235),max(2,int(scale*.04)))
        else: rounded(d,box,int(scale*.22),rgba(dark,alpha),rgba(edge,235),max(2,int(scale*.04)))
        label={'plus':'+','minus':'−','ls':'L3','rs':'R3'}.get(ctl,'')
        f=font(scale*(.40 if len(label)<3 else .32)); tb=d.textbbox((0,0),label,font=f); tw=tb[2]-tb[0]; th=tb[3]-tb[1]
        d.text(((w-tw)/2,(h-th)/2-tb[1]),label,font=f,fill=rgba(pal['bright'],250))
    return im

def main():
    lines=SRC.read_text().splitlines()
    layouts={}
    sprites=[]
    for line in lines:
        if not line or line.startswith('#'): continue
        p=line.split('\t')
        if p[0]=='layout':
            name=p[1]; layouts[name]=(p[4],int(p[2]),int(p[3]))
        elif p[0]=='sprite':
            sprites.append((p[1],p[2],p[3],p[4],int(p[5]),int(p[6]),int(p[7]),int(p[8])))
    OUT.mkdir(parents=True,exist_ok=True)
    for character,pal in PALETTES.items():
        for scheme in ('standard','classic'):
            prefix=f'{character}_{scheme}'
            for layout,(atlas_name,dw,dh) in layouts.items():
                sample=Image.open(OUT/atlas_name).convert('RGBA')
                for xbox in (False, True):
                    atlas=Image.new('RGBA',sample.size,(0,0,0,0))
                    for lay,ctl,part,state,x,y,w,h in sprites:
                        if lay!=layout: continue
                        sprite=make_sprite(w,h,ctl,part,state,part,character,pal,scheme,xbox=xbox)
                        atlas.alpha_composite(sprite,(x,y))
                    suffix = f'_xbox_{layout}.png' if xbox else f'_{layout}.png'
                    target=OUT/f'{prefix}{suffix}'; atlas.save(target,optimize=True)
            tsv=OUT/f'{prefix}_theme.tsv'
            if not tsv.exists(): shutil.copy2(SRC,tsv)
    # Legacy generic names are used by setupActiveTheme's disk copy path.
    for character in ('sonic','shadow'):
        for layout in ('phone','tablet'):
            shutil.copy2(OUT/f'{character}_standard_{layout}.png',OUT/f'{character}_{layout}.png')
        shutil.copy2(OUT/f'{character}_standard_theme.tsv',OUT/f'{character}_theme.tsv')
    for layout in ('phone','tablet'):
        shutil.copy2(OUT/f'shadow_standard_{layout}.png',OUT/f'{layout}.png')
    # The porter packages generic filenames; the runtime uses prefixed variants.
    shutil.copy2(OUT/'shadow_standard_theme.tsv', OUT/'theme.tsv')
    shutil.copy2(OUT/'shadow_standard_phone.png', OUT/'phone.png')
    shutil.copy2(OUT/'shadow_standard_tablet.png', OUT/'tablet.png')
    print('Redrew Sonic and Shadow standard/classic atlases with unchanged control geometry.')

if __name__=='__main__': main()

def make_layout_preview(character='sonic', layout='phone', scheme='standard'):
    from PIL import ImageFilter
    tsv=(OUT/f'{character}_{scheme}_theme.tsv').read_text().splitlines()
    rows=[line.split('\t') for line in tsv if line and not line.startswith('#')]
    meta=next(p for p in rows if p[0]=='layout' and p[1]==layout)
    W,H=int(meta[2]),int(meta[3]); atlas=Image.open(OUT/f'{character}_{scheme}_{layout}.png').convert('RGBA')
    pos={}
    for line in (ROOT/'nxnative/dm/android/overlay_default.tsv').read_text().splitlines():
        if line and not line.startswith('#'):
            p=line.split('\t')
            if p[0]==layout: pos[p[1]]=p
    bg=Image.new('RGBA',(W,H),(16,23,36,255)); bd=ImageDraw.Draw(bg)
    for i in range(7):
        y=int(H*(.12+i*.13)); col=(22+i*2,34+i*2,50+i*2,255)
        bd.line((0,y,W,y-int(H*.04)),fill=col,width=max(1,H//140))
    # A subtle center lane keeps the input art readable without pretending to be a game screenshot.
    bd.polygon([(W*.31,0),(W*.69,0),(W*.76,H),(W*.24,H)],fill=(19,30,46,175))
    scale=float(meta[5]); alpha=float(next(p[1] for p in rows if p[0]=='alpha'))
    controls={}
    for name,p in pos.items():
        anchor=float(p[3]); x=(anchor*W+float(p[4])*H); y=float(p[5])*H
        if anchor!=.5 and float(p[5])>.15: y=H-(1-float(p[5]))*H
        controls[name]=(x,y)
    for p in rows:
        if p[0]!='sprite' or p[1]!=layout: continue
        _,_,ctl,part,state,x,y,w,h,ox,oy=p
        if state not in ('idle','knob'): continue
        if ctl not in controls: continue
        cx,cy=controls[ctl]
        ix,iy,iw,ih=map(int,(float(x),float(y),float(w),float(h)))
        sprite=atlas.crop((ix,iy,ix+iw,iy+ih))
        sw,sh=max(1,round(iw/scale)),max(1,round(ih/scale))
        sprite=sprite.resize((sw,sh),Image.Resampling.LANCZOS)
        al=sprite.getchannel('A').point(lambda a:int(a*alpha)); sprite.putalpha(al)
        dest=(round(cx+float(ox)*H/float(meta[3])),round(cy+float(oy)*H/float(meta[3])))
        bg.alpha_composite(sprite,dest)
    out=OUT/f'preview_{character}_{scheme}_{layout}.png'; bg.convert('RGB').save(out)
    return out
