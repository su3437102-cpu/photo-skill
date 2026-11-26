"""Render a research-oriented color profile report (PNG) from analysis JSON."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageCms
from color_math import lab_to_rgb
from photo_io import load_photo, to_uint8

PAPER="#F5F4F0"; TEXT="#202720"; MUTED="#647068"; RULE="#DDDCD5"; ACCENT="#3C7667"

def fonts():
    paths=[
        (Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts/msyh.ttc",Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts/msyhbd.ttc",0),
        (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),2),
    ]
    for reg,bold,idx in paths:
        if reg.exists() and bold.exists():
            return lambda size,heavy=False:ImageFont.truetype(str(bold if heavy else reg),size,index=idx),True
    path=Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    if path.exists():return lambda size,heavy=False:ImageFont.truetype(str(path),size),False
    return lambda size,heavy=False:ImageFont.load_default(size=size),False

def hue_swatches():
    colors=[]
    for h in (np.arange(36)+.5)*10:
        for c in (45,35,25,15,5):
            lch=[65,c*np.cos(np.radians(h)),c*np.sin(np.radians(h))]
            rgb=lab_to_rgb(lch)
            if np.all((rgb>=0)&(rgb<=1)):break
        colors.append(tuple(np.rint(np.clip(rgb,0,1)*255).astype(int)))
    return colors

NAMES={"single_hue":("主导单色相","Dominant single hue"),"analogous_arc":("主导邻近色弧","Dominant analogous arc"),"opposed":("对向色","Opposed"),"split_opposed":("分裂对向","Split opposed"),"triad":("三角","Triad"),"rectangle":("矩形","Rectangle"),"square":("方形","Square")}

def make_report(data,region="image",photo=None,reference_photo=None):
    F,zh=fonts()
    def t(z,e):return z if zh else e
    a=data["image"]; b=data.get("reference")
    if region not in a["regions"] or (b and region not in b["regions"]):
        raise ValueError("Requested region does not exist in all displayed images.")
    if reference_photo and not b:
        raise ValueError("--reference-photo requires compare JSON.")
    photos=[photo,reference_photo] if b else [photo]
    if b and bool(photo)!=bool(reference_photo):
        raise ValueError("Provide both photo paths or neither for compare.")
    col_width=758 if b else 1280
    margin=46;gap=36; width=col_width*(2 if b else 1)+gap*(1 if b else 0)+2*margin
    photo_h=290 if any(photos) else 0
    top=160+photo_h
    nrows=max((len(a["regions"]),len(b["regions"]) if b else 0))
    # Include complete swatches in two rows; detail all other region fractions as strips only.
    lower=top+840
    height=lower+max(0,nrows-1)*58+125+(100 if b else 0)
    canvas=Image.new("RGB",(width,height),PAPER);d=ImageDraw.Draw(canvas)
    def text(x,y,s,size=22,bold=False,color=TEXT,anchor=None):
        d.text((x,y),str(s),font=F(size,bold),fill=color,anchor=anchor)
    text(margin,26,t("摄影配色分析","Photographic color profile"),44,True)
    text(margin,87,t("CIELAB D65 · 颜色面积、空间分布与色相几何 · 不等于审美评分","CIELAB D65 | Color area, spatial layout and hue geometry | Not an aesthetic score"),21,color=MUTED)
    text(width-margin,33,t("区域: ","Region: ")+region,21,color=MUTED,anchor="ra")
    def heading(x,y,s,w):
        d.line((x,y-9,x+w,y-9),fill=RULE,width=2)
        text(x,y,s,23,True)
    def strip(x,y,w,h,palette):
        cumulative=0
        for p in palette:
            start=x+round(w*cumulative);cumulative+=p["area_fraction"]
            end=x+round(w*cumulative)
            if end>start:d.rectangle((start,y,end-1,y+h),fill=p["hex"])
    huecolors=hue_swatches()
    shared_hue_max=max(1.0,max(max(obj["regions"][region]["hue_area_histogram_36"])/obj["regions"][region]["count"]*100 for obj in ([a,b] if b else [a])))
    for col,obj in enumerate([a,b] if b else [a]):
        x=margin+col*(col_width+gap);w=col_width;r=obj["regions"][region]
        if photos[col]:
            if obj["source"].get("source_sha256"):
                h=hashlib.sha256()
                with Path(photos[col]).open("rb") as stream:
                    for block in iter(lambda:stream.read(1024*1024),b""):h.update(block)
                if h.hexdigest()!=obj["source"]["source_sha256"]:raise ValueError("Photo digest does not match the analyzed source.")
            rgba,_=load_photo(photos[col])
            if [rgba.shape[1],rgba.shape[0]]!=obj["source"]["analysis_size"]:raise ValueError("Photo size does not match analysis metadata.")
            image=Image.fromarray(to_uint8(rgba))
            scale=min(w/image.width,(photo_h-24)/image.height)
            image=image.resize((max(1,round(image.width*scale)),max(1,round(image.height*scale))),Image.Resampling.LANCZOS)
            canvas.paste(image,(x+(w-image.width)//2,138+(photo_h-24-image.height)//2),image.getchannel("A"))
        heading(x,top,t("分析图 · 主色板","Image | Dominant palette") if col==0 else t("参考图 · 主色板","Reference | Dominant palette"),w)
        strip(x,top+45,w,48,r["palette"])
        sw_cols=6; cell=w/sw_cols
        for i,p in enumerate(r["palette"]):
            xx=x+(i%sw_cols)*cell;yy=top+106+(i//sw_cols)*66
            d.rounded_rectangle((xx,yy,xx+42,yy+42),radius=5,fill=p["hex"],outline=RULE)
            text(xx+48,yy-1,p["hex"],13,True)
            text(xx+48,yy+19,f"{100*p['area_fraction']:.1f}%",14,color=MUTED)
        y=top+250
        heading(x,y,t("色彩指标","Color metrics"),w)
        labels=[(t("平均明度 L*","Mean L*"),r["lightness_mean"]),
                (t("平均色度 C*","Mean C*"),r["chroma_mean"]),
                (t("综合色彩丰富度","Colorfulness"),r["colorfulness_hasler_susstrunk"]),
                (t("有效色相面积","Eligible hue area"),100*r["chromatic_fraction"])]
        for i,(name,v) in enumerate(labels):
            xx=x+i*w/4
            text(xx,y+44,name,15,color=MUTED)
            text(xx,y+64,f"{v:.1f}"+("%" if i==3 else ""),29,True)
        y=top+370
        heading(x,y,t("色相分布 · 面积权重","Hue distribution | Area weights"),w)
        h=np.asarray(r["hue_area_histogram_36"],float)/r["count"]*100
        chartx=x+8;cw=(w-16)/36;charttop=y+45;charth=110
        d.line((chartx,charttop+charth,chartx+w-16,charttop+charth),fill=RULE,width=2)
        maximum=shared_hue_max
        for i,val in enumerate(h):
            hh=round(val/maximum*charth)
            if hh:d.rectangle((chartx+cw*i,charttop+charth-hh,chartx+cw*(i+1)-2,charttop+charth),fill=huecolors[i])
        for ang in [0,90,180,270,360]:
            text(chartx+(w-16)*ang/360,charttop+charth+5,f"{ang}°",12,color=MUTED,anchor="ma")
        text(x,y+190,t("纵轴最大桶:","Peak bin: ")+f" {maximum:.1f}%",14,color=MUTED)
        y=top+598
        heading(x,y,t("色相几何 / 空间分布","Hue geometry / Spatial layout"),w)
        compat=r["geometry"]["compatible_geometries"]
        match={f["geometry"]:f for f in r["geometry"]["fits"]}
        geom=" · ".join(t(*NAMES[n])+f" {match[n]['chroma_weighted_coverage']*100:.0f}%" for n in compat) or t("无可靠匹配","No supported fit")
        # Keep long lists legible, wrap lines by measured width.
        words=geom.split(" · ");lines=[];line=""
        for word in words:
            cand=(line+" · " if line else "")+word
            if d.textlength(cand,font=F(18))>w*.56 and line:lines.append(line);line=word
            else:line=cand
        if line:lines.append(line)
        text(x,y+43,t("几何适配（非评分）","Compatible geometry (not rating)"),16,color=MUTED)
        for j,line in enumerate(lines[:3]):text(x,y+70+23*j,line,18,True)
        # Adjacency and important swatches.
        pairs=sorted(r["pairs"],key=lambda p:p.get("boundary_edge_count",0),reverse=True)
        if pairs:
            p=pairs[0]; c1=r["palette"][p["a"]];c2=r["palette"][p["b"]]
            text(x,y+150,t("颜色对示例","Pair example"),15,color=MUTED)
            d.rectangle((x,y+176,x+29,y+205),fill=c1["hex"]);d.rectangle((x+29,y+176,x+58,y+205),fill=c2["hex"])
            text(x+69,y+175,f"ΔE00 {p['delta_e00']:.1f} · ΔL* {p['delta_lightness']:.1f}",17)
        if region=="image":
            spatial=obj["spatial_global_palette"]
            gx=x+w-165;gy=y+48;cs=48
            for cell_data in spatial["cells"]:
                left=gx+cell_data["col"]*(cs+2);upper=gy+cell_data["row"]*(cs+2);idx=cell_data["dominant_palette_id"]
                color=r["palette"][idx]["hex"] if idx is not None else RULE
                d.rectangle((left,upper,left+cs,upper+cs),fill=color,outline=RULE)
                if idx is not None:
                    lum=r["palette"][idx]["lightness"];text(left+cs/2,upper+cs/2,str(idx+1),17,True,"#F9F9F9" if lum<55 else "#16211D",anchor="mm")
            text(gx,gy+156,t("3×3 主色网格","3×3 dominant grid"),13,color=MUTED)
        y=lower
        for name,rr in obj["regions"].items():
            if name==region:continue
            label=name if name not in ("image","subject","background") else {"image":t("全图","Image"),"subject":t("主体","Subject"),"background":t("背景","Background")}[name]
            text(x,y+8,label,17,True)
            strip(x+w*.28,y,w*.72,26,rr["palette"])
            y+=58
    footer=height-90
    if b:
        comp=data["comparison"][region]
        text(margin,footer-63,t("配色差异：","Palette difference: ")+f"   ΔE00 {comp['bidirectional_area_weighted_nearest_delta_e00']:.2f}    ·    RGB TV {comp['joint_rgb_64_total_variation']:.3f}",22,True)
    d.line((margin,footer-12,width-margin,footer-12),fill=RULE,width=2)
    text(margin,footer,t("量化区域与面积近似描述颜色结构；色相匹配、色差和模型值均不能单独判断好坏。","Quantified areas describe color structure; hue fit and color difference do not establish photographic quality."),17,color=MUTED)
    return canvas

def main():
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument("measurements",type=Path)
    cli.add_argument("--output",required=True,type=Path)
    cli.add_argument("--region",default="image");cli.add_argument("--photo",type=Path);cli.add_argument("--reference-photo",type=Path)
    args=cli.parse_args()
    if args.output.exists() or args.output.is_symlink() or args.output.suffix.lower()!=".png":cli.error("Use a new .png output.")
    try:
        data=json.loads(args.measurements.read_text(encoding="utf-8-sig"))
        im=make_report(data,args.region,args.photo,args.reference_photo)
        with args.output.open("xb") as stream:im.save(stream,"PNG",icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
        print(args.output)
    except (KeyError,TypeError,ValueError,OSError) as err:
        print(f"photo-color-report: {err}",file=sys.stderr);return 2
    return 0
if __name__=="__main__":raise SystemExit(main())
