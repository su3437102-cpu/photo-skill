"""Measure photographic palettes, color relationships and geometric hue fit; never edit the image."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import warnings
import numpy as np
from PIL import Image
from photo_io import load_photo, parse_box, pixel_bounds, valid_mask, to_uint8
from color_math import rgb_to_lab, lch, hue_distance, delta_e00, ou_luo_pair

RULES=json.loads((Path(__file__).resolve().parents[1]/"references/rules.json").read_text())
B=RULES["rgb_quantization_bits"]; SIDE=1<<B; TOTAL=SIDE**3
HB=RULES["hue_bins"]
C_MIN=RULES["chromatic_min_c"]

def rgb_ids(rgb):
    q=(rgb>>(8-B)).astype(np.int32)
    return (q[...,0]*SIDE+q[...,1])*SIDE+q[...,2]

def entropy(hist):
    vals=np.asarray(hist,dtype=float)
    if vals.sum()==0:return None
    p=vals[vals>0]/vals.sum()
    return float(-(p*np.log2(p)).sum())

def weighted_percentile(values,weights,qs):
    order=np.argsort(values,kind="stable")
    v=values[order]; w=weights[order]
    idx=np.searchsorted(np.cumsum(w),np.asarray(qs)*w.sum(),side="left")
    return v[np.minimum(idx,len(v)-1)]

class Accumulator:
    def __init__(self):
        self.counts=np.zeros(TOTAL,np.int64)
        self.sums=np.zeros((TOTAL,3),np.float64)
        self.rg_yb_sum=np.zeros(2,np.float64)
        self.rg_yb_sq=np.zeros(2,np.float64)
    def add(self,rgb):
        if not len(rgb):return
        idx=rgb_ids(rgb)
        self.counts+=np.bincount(idx,minlength=TOTAL)
        for ch in range(3):
            self.sums[:,ch]+=np.bincount(idx,weights=rgb[:,ch],minlength=TOTAL)
        r,g,b=rgb.astype(np.float64).T
        opp=np.stack((r-g,(r+g)/2-b),axis=1)
        self.rg_yb_sum+=opp.sum(axis=0)
        self.rg_yb_sq+=(opp*opp).sum(axis=0)
    def bins(self):
        used=np.flatnonzero(self.counts)
        n=self.counts[used]
        rgb=self.sums[used]/n[:,None]
        return used,n,rgb,rgb_to_lab(rgb/255)
    def colorfulness(self):
        n=self.counts.sum()
        m=self.rg_yb_sum/n
        var=np.maximum(self.rg_yb_sq/n-m*m,0)
        return float(np.sqrt(var.sum())+.3*np.sqrt((m*m).sum()))

def eligible(lch_values):
    L,C,_=lch_values.T
    lo,hi=RULES["chromatic_lightness_range"]
    return (C>=C_MIN)&(L>=lo)&(L<=hi)

def fit_geometry(hue_area,hue_chroma,chromatic_fraction,eligible_count):
    if chromatic_fraction<RULES["min_chromatic_fraction_for_fit"] or eligible_count<RULES["min_region_pixels"] or hue_chroma.sum()<=0:
        return {"status":"insufficient_chromatic_evidence","fits":[],"compatible_geometries":[]}
    angles=(np.arange(HB)+.5)*360/HB
    w=hue_chroma/hue_chroma.sum()
    fits=[]
    rotations=np.arange(0,360,RULES["geometry_rotation_step_deg"])
    for name,t in RULES["geometry_templates"].items():
        centers=(rotations[:,None]+np.array(t["offsets"])[None,:])%360
        d=hue_distance(angles[None,:,None],centers[:,None,:])
        nearest=d.argmin(axis=-1)
        mind=d.min(axis=-1)
        outside=np.maximum(0,mind-t["half_width"])
        residual=outside@w
        mean= mind@w
        # For each rotation require evidence in every arm before declaring compatibility.
        cover=mind<=t["half_width"]
        cover_weight=cover@w
        arm=np.stack([((nearest==i)&cover)@w for i in range(len(t["offsets"]))],axis=1)
        compatible=(cover_weight>=RULES["minimum_scheme_coverage"]) & (arm.min(axis=1)>=RULES["minimum_arm_weight"])
        ids=np.flatnonzero(compatible)
        if not len(ids):ids=np.arange(len(rotations))
        # Minimum excess angle, then nearest-center angle, then stable rotation.
        j=int(ids[np.lexsort((rotations[ids],mean[ids],residual[ids]))[0]])
        fits.append({"geometry":name,"rotation_deg":int(rotations[j]),
                     "centers_deg":centers[j].tolist(),"half_width_deg":t["half_width"],
                     "chroma_weighted_coverage":float(cover_weight[j]),
                     "mean_outside_sector_deg":float(residual[j]),
                     "arm_chroma_weights":arm[j].tolist(),
                     "all_arms_supported":bool(arm[j].min()>=RULES["minimum_arm_weight"]),
                     "geometrically_compatible":bool(compatible[j])})
    return {"status":"measured","fits":fits,
            "compatible_geometries":[f["geometry"] for f in fits if f["geometrically_compatible"]]}

def distances_sq(lab,centers):
    return ((lab[:,None,:]-centers[None,:,:])**2).sum(-1)

def extract_palette(used,weights,rgb,lab,k):
    # deterministic weighted farthest-first initialization, weighted Lloyd iterations.
    first=int(np.argmax(weights))
    centers=[lab[first]]
    min_d=((lab-centers[0])**2).sum(1)
    for _ in range(1,min(k,len(lab))):
        idx=int(np.argmax(min_d*weights))
        if min_d[idx]<1e-10:break
        centers.append(lab[idx]);min_d=np.minimum(min_d,((lab-lab[idx])**2).sum(1))
    centers=np.asarray(centers)
    for _ in range(RULES["palette_max_iterations"]):
        labels=distances_sq(lab,centers).argmin(1)
        new=[]
        for i in range(len(centers)):
            mask=labels==i
            if mask.any():new.append(np.average(lab[mask],axis=0,weights=weights[mask]))
        new=np.asarray(new)
        if new.shape==centers.shape and np.max(np.abs(new-centers))<1e-5:
            centers=new;break
        centers=new
    # Represent each cluster using measured RGB-bin neighborhood (not out-of-gamut lab centroid).
    # Merge near-duplicate representatives; reassign and recompute until stable.
    while True:
        labels=distances_sq(lab,centers).argmin(1)
        reps=[];areas=[]
        for i in range(len(centers)):
            mask=labels==i
            if not mask.any():continue
            group=lab[mask];gw=weights[mask]
            target=np.average(group,axis=0,weights=gw)
            pos=np.flatnonzero(mask)[np.argmin(((group-target)**2).sum(1))]
            reps.append(pos);areas.append(int(gw.sum()))
        reps=np.asarray(reps);areas=np.asarray(areas)
        order=np.argsort(-areas,kind="stable")
        reps=reps[order]
        keep=[]
        for pos in reps:
            if not keep or np.all(delta_e00(lab[pos],lab[keep])>=RULES["palette_merge_delta_e00"]):
                keep.append(int(pos))
        if len(keep)==len(centers):
            centers=lab[keep];break
        centers=lab[keep]
    labels=distances_sq(lab,centers).argmin(1)
    areas=np.bincount(labels,weights=weights,minlength=len(centers))
    order=np.argsort(-areas,kind="stable")
    centers=centers[order]
    chosen=np.asarray(keep)[order]
    labels=distances_sq(lab,centers).argmin(1)
    palette=[]; total=int(weights.sum())
    for i,index in enumerate(chosen):
        m=labels==i
        count=int(weights[m].sum())
        code=np.rint(rgb[index]).astype(np.uint8)
        # Recompute Lab from exactly displayed swatch code; avoid mismatched hex/Lab.
        color=rgb_to_lab(code/255)
        L,C,H=lch(color)
        palette.append({"id":i,"hex":"#%02X%02X%02X"%tuple(code),"rgb":code.tolist(),
                        "lab_d65":color.tolist(),"lightness":float(L),"chroma":float(C),
                        "hue_deg":float(H) if bool(eligible(np.array([[L,C,H]]))[0]) else None,
                        "pixel_count":count,"area_fraction":count/total,
                        "role":"area_dominant" if i==0 else "supporting_or_other",
                        "cluster_mean_delta_e00":float(np.average(delta_e00(lab[m],color),weights=weights[m])) if count else None})
    # Flag potential accents from area and color distance; never claim visual salience.
    lo,hi=RULES["accent_area_range"]
    for p in palette[1:]:
        if lo<=p["area_fraction"]<=hi and p["chroma"]>=RULES["accent_min_c"] and float(delta_e00(p["lab_d65"],palette[0]["lab_d65"]))>=RULES["accent_min_delta_e00"]:
            p["role"]="potential_color_accent"
    lut=np.full(TOTAL,-1,dtype=np.int16);lut[used]=labels
    return palette,lut

def pair_metrics(palette):
    pairs=[]
    for i,a in enumerate(palette):
        for b in palette[i+1:]:
            h= None if a["hue_deg"] is None or b["hue_deg"] is None else float(hue_distance(a["hue_deg"],b["hue_deg"]))
            pairs.append({"a":a["id"],"b":b["id"],"delta_e00":float(delta_e00(a["lab_d65"],b["lab_d65"])),
                          "delta_lightness":float(abs(a["lightness"]-b["lightness"])),
                          "delta_chroma":float(abs(a["chroma"]-b["chroma"])),"hue_angle_difference_deg":h,
                          "ou_luo_2006_isolated_pair_model":ou_luo_pair(a["lab_d65"],b["lab_d65"])})
    return pairs

def summarize(acc,k):
    used,n,rgb,lab=acc.bins()
    total=int(n.sum())
    if total==0:return {"count":0},None
    polar=lch(lab); L,C,H=polar.T
    good=eligible(polar)
    huebin=np.floor(H[good]/(360/HB)).astype(int).clip(0,HB-1)
    hue_area=np.bincount(huebin,weights=n[good],minlength=HB)
    hue_chroma=np.bincount(huebin,weights=n[good]*C[good],minlength=HB)
    chrom_count=int(n[good].sum()); frac=chrom_count/total
    palette,lut=extract_palette(used,n,rgb,lab,k)
    ql=weighted_percentile(L,n,[.05,.50,.95]); qc=weighted_percentile(C,n,[.05,.50,.95])
    # Small saturated colors can be missed by the dominant palette; list hue sectors.
    hue_peaks=[]
    for i,pixels in enumerate(hue_area):
        if pixels/total>=RULES["accent_area_range"][0] and pixels/total<=RULES["accent_area_range"][1]:
            hue_peaks.append({"hue_bin_deg":[i*360/HB,(i+1)*360/HB],"area_fraction":float(pixels/total)})
    # Compact joint RGB distribution: four bins per encoded channel; counts per image.
    q=(used//(SIDE*SIDE), (used//SIDE)%SIDE, used%SIDE)
    hist64=np.bincount((q[0]>>(B-2))*16+(q[1]>>(B-2))*4+(q[2]>>(B-2)),weights=n,minlength=64)
    # An explicitly labeled circular warm/cool axis, NOT temperature or color-science universal.
    axis=np.cos(np.radians(H[good]-60))
    nw=n[good]
    warm_axis={"reference_axis_deg":60,"opposite_axis_deg":240,
               "positive_area_fraction_of_chromatic":float(nw[axis>.2].sum()/chrom_count) if chrom_count else None,
               "negative_area_fraction_of_chromatic":float(nw[axis<-.2].sum()/chrom_count) if chrom_count else None,
               "ambiguous_area_fraction_of_chromatic":float(nw[np.abs(axis)<=.2].sum()/chrom_count) if chrom_count else None,
               "mean_projection":float(np.average(axis,weights=nw)) if chrom_count else None}
    result={"count":total,"joint_rgb_histogram_64":hist64.astype(int).tolist(),
            "warm_cool_axis_proxy":warm_axis,
            "palette_area_entropy_bits":entropy([p["pixel_count"] for p in palette]),"palette":palette,"pairs":pair_metrics(palette),
            "palette_requested_size":k,"palette_actual_size":len(palette),
            "palette_error_mean_delta_e00":float(sum(p["area_fraction"]*(p["cluster_mean_delta_e00"] or 0) for p in palette)),
            "lightness_mean":float(np.average(L,weights=n)),"lightness_p05_p50_p95":ql.tolist(),
            "lightness_rms":float(np.sqrt(np.average((L-np.average(L,weights=n))**2,weights=n))),
            "chroma_mean":float(np.average(C,weights=n)),"chroma_p05_p50_p95":qc.tolist(),
            "chromatic_count":chrom_count,"chromatic_fraction":frac,"noneligible_hue_fraction":1-frac,
            "low_chroma_fraction":float(n[C<C_MIN].sum()/total),
            "hue_area_histogram_36":hue_area.astype(int).tolist(),
            "hue_chroma_weight_histogram_36":hue_chroma.tolist(),
            "hue_entropy_bits":entropy(hue_area),
            "hue_small_area_bins":hue_peaks,
            "colorfulness_hasler_susstrunk":acc.colorfulness(),
            "geometry":fit_geometry(hue_area,hue_chroma,frac,chrom_count)}
    return result,lut

def boxmask(shape,box):
    mask=np.zeros(shape[:2],bool)
    x1,y1,x2,y2=pixel_bounds(mask,box)
    mask[y1:y2,x1:x2]=True
    return mask

def image_mask(path,shape):
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        with Image.open(path) as im:
            if im.format!="PNG" or im.mode not in ("1","L") or im.size!=(shape[1],shape[0]) or getattr(im,"n_frames",1)!=1:
                raise ValueError("Mask must be a single-channel 1/L PNG matching the EXIF-oriented photo dimensions.")
            return np.asarray(im.convert("L"))>=128

def parse_named(value,is_mask=False):
    name,sep,payload=value.partition("=")
    if not sep or not name or not payload or not name.replace("_","").replace("-","").isalnum() or len(name)>35:
        raise argparse.ArgumentTypeError("Use NAME=value, letters/numbers/hyphens/underscores, max 35 chars.")
    if name in ("image","subject","background"):raise argparse.ArgumentTypeError("Reserved region name.")
    return name,Path(payload) if is_mask else parse_box(payload)

def spatial_summary(codes,valid,lut,stats):
    # Exact counted grid and 4-neighbor adjacency in global quantized palette assignment.
    h,w=valid.shape; n=len(stats["palette"])
    labels=np.full((h,w),-1,np.int8)
    rows=max(1,min(256,500000//w))
    for y in range(0,h,rows):
        batch=slice(y,y+rows)
        m=valid[batch]
        labels[batch][m]=lut[rgb_ids(codes[batch][m,:3])]
    grid=[];g=RULES["grid_size"]
    for r in range(g):
        for c in range(g):
            a=labels[h*r//g:h*(r+1)//g,w*c//g:w*(c+1)//g]
            ids=a[a>=0]
            count=np.bincount(ids,minlength=n);total=int(count.sum())
            grid.append({"row":r,"col":c,"count":total,"palette_area_fractions":(count/total).tolist() if total else None,
                         "dominant_palette_id":int(count.argmax()) if total else None})
    adjacency=np.zeros(n*n,np.int64);total_edges=0
    for y in range(0,h,rows):
        batch=labels[y:y+rows]
        directions=[(batch[:,:-1],batch[:,1:])]
        vertical=labels[y:min(y+rows,h-1)]
        directions.append((vertical,labels[y+1:min(y+rows,h-1)+1]))
        for a,b in directions:
            ok=(a>=0)&(b>=0)
            total_edges+=int(ok.sum())
            a=a[ok].astype(np.int32);b=b[ok].astype(np.int32)
            lo=np.minimum(a,b);hi=np.maximum(a,b)
            adjacency+=np.bincount(lo*n+hi,minlength=n*n)
    across=sum(int(adjacency[i*n+j]) for i in range(n) for j in range(i+1,n))
    for pair in stats["pairs"]:
        count=int(adjacency[pair["a"]*n+pair["b"]])
        pair.update(boundary_edge_count=count,share_of_different_palette_edges=count/across if across else None)
    return {"grid_size":g,"cells":grid,"valid_neighbor_edges":total_edges,
            "different_palette_edges":across,"different_palette_edge_fraction":across/total_edges if total_edges else None}

def relationship(a,b):
    pa,pb=a["palette"],b["palette"]
    ca=np.asarray([p["lab_d65"] for p in pa]); cb=np.asarray([p["lab_d65"] for p in pb])
    wa=np.asarray([p["area_fraction"] for p in pa]); wb=np.asarray([p["area_fraction"] for p in pb])
    d=delta_e00(ca[:,None,:],cb[None,:,:])
    a_to_b=d.min(1); b_to_a=d.min(0)
    ha=np.asarray(a["joint_rgb_histogram_64"],float)/a["count"]
    hb=np.asarray(b["joint_rgb_histogram_64"],float)/b["count"]
    h1=np.asarray(a["hue_area_histogram_36"],float);h2=np.asarray(b["hue_area_histogram_36"],float)
    hue_tv=float(.5*np.abs(h1/h1.sum()-h2/h2.sum()).sum()) if h1.sum()>0 and h2.sum()>0 else None
    return {"joint_rgb_64_total_variation":float(.5*np.abs(ha-hb).sum()),
            "eligible_hue_36_total_variation":hue_tv,
            "a_lightness_mean_minus_b":a["lightness_mean"]-b["lightness_mean"],
            "a_chroma_mean_minus_b":a["chroma_mean"]-b["chroma_mean"],
            "bidirectional_area_weighted_nearest_delta_e00":float((wa@a_to_b+wb@b_to_a)/2),
            "a_to_b_weighted_nearest_delta_e00":float(wa@a_to_b),
            "b_to_a_weighted_nearest_delta_e00":float(wb@b_to_a),
            "a_dominant_to_b_dominant_delta_e00":float(d[0,0]),
            "a_to_b_nearest_palette":[{"a_id":i,"b_id":int(d[i].argmin()),"delta_e00":float(a_to_b[i])} for i in range(len(pa))],
            "chromatic_fraction_difference":a["chromatic_fraction"]-b["chromatic_fraction"],
            "colorfulness_difference":a["colorfulness_hasler_susstrunk"]-b["colorfulness_hasler_susstrunk"]}

def analyze(path,k,subject=None,subject_mask=None,exclude=(),regions=(),region_masks=()):
    rgba,meta=load_photo(path); shape=rgba.shape
    with Path(path).open("rb") as stream:
        digest=hashlib.file_digest(stream,"sha256").hexdigest() if hasattr(hashlib,"file_digest") else None
    if digest is None:
        h=hashlib.sha256()
        with Path(path).open("rb") as stream:
            for block in iter(lambda:stream.read(1024*1024),b""):h.update(block)
        digest=h.hexdigest()
    meta["source_sha256"]=digest
    codes=to_uint8(rgba);valid=valid_mask(rgba); del rgba
    before_valid=int(valid.sum())
    for box in exclude:valid &= ~boxmask(shape,box)
    total=int(valid.sum())
    if total<RULES["min_region_pixels"]:raise ValueError("Too few visible pixels after exclusions.")
    masks={"image":valid}; definitions={"image":{"kind":"all_valid"}}
    skipped=[]
    if subject or subject_mask:
        m=(image_mask(subject_mask,shape) if subject_mask else boxmask(shape,subject))&valid
        if m.sum()<RULES["min_region_pixels"]:raise ValueError("Too few valid subject pixels.")
        masks["subject"]=m; definitions["subject"]={"kind":"confirmed_mask" if subject_mask else "rectangle_proxy","mask":str(subject_mask) if subject_mask else None,"box":subject}
        bg=valid&~m
        if bg.sum()>=RULES["min_region_pixels"]:masks["background"]=bg;definitions["background"]={"kind":"valid_complement"}
        else:skipped.append({"region":"background","reason":"too_few_pixels"})
    for name,value in list(regions)+list(region_masks):
        if name in definitions:raise ValueError("Duplicate region name: "+name)
        ismask=isinstance(value,Path)
        m=(image_mask(value,shape) if ismask else boxmask(shape,value))&valid
        definitions[name]={"kind":"confirmed_mask" if ismask else "rectangle_proxy","mask":str(value) if ismask else None,"box":None if ismask else value}
        if m.sum()<RULES["min_region_pixels"]:skipped.append({"region":name,"reason":"too_few_pixels"});continue
        masks[name]=m
    acc={name:Accumulator() for name in masks}; rows=max(1,min(256,500000//shape[1]))
    for y in range(0,shape[0],rows):
        sl=slice(y,y+rows)
        for name,m in masks.items():acc[name].add(codes[sl][m[sl],:3])
    result={};global_lut=None
    for name,a in acc.items():
        result[name],lut=summarize(a,k)
        if name=="image":global_lut=lut
    spatial=spatial_summary(codes,valid,global_lut,result["image"])
    return {"version":RULES["version"],"path":str(path),"source":meta,
            "method":{"color_space":"sRGB to CIELAB D65","rgb_bin_bits_per_channel":B,
                      "palette_area":"full-resolution valid-pixel counts assigned by quantized RGB-bin representatives",
                      "hue_fit":"36-bin chroma-weighted CIELAB hue geometry, not an aesthetic model",
                      "quantized_color_measurements":True,"aesthetic_score":None, "pair_model":"Ou-Luo 2006 Eq. 11 for isolated pairs only; not validated for full photos"},
            "exclude_rectangles":list(exclude),"excluded_visible_pixel_count":before_valid-total,
            "region_definitions":definitions,"skipped_regions":skipped,"regions":result,
            "spatial_global_palette":spatial,
            "subject_background":relationship(result["subject"],result["background"]) if "subject" in result and "background" in result else None,
            "warnings":["No universal harmony or quality score. Hue geometry is descriptive; hue is unreliable near neutrals/extreme lightness.",
                        "Palette fractions are area, not visual salience. Rectangles are proxies; named regions may overlap."]}

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=["analyze","compare"])
    cli.add_argument("input",type=Path)
    cli.add_argument("--reference",type=Path)
    cli.add_argument("--colors",type=int,default=RULES["palette_default_size"])
    group=cli.add_mutually_exclusive_group();group.add_argument("--subject",type=parse_box);group.add_argument("--subject-mask",type=Path)
    cli.add_argument("--exclude",type=parse_box,action="append",default=[])
    cli.add_argument("--region",type=parse_named,action="append",default=[],metavar="NAME=X,Y,W,H")
    cli.add_argument("--region-mask",type=lambda v:parse_named(v,True),action="append",default=[],metavar="NAME=PATH")
    ref=cli.add_mutually_exclusive_group();ref.add_argument("--reference-subject",type=parse_box);ref.add_argument("--reference-subject-mask",type=Path)
    cli.add_argument("--reference-exclude",type=parse_box,action="append",default=[])
    cli.add_argument("--reference-region",type=parse_named,action="append",default=[],metavar="NAME=X,Y,W,H")
    cli.add_argument("--reference-region-mask",type=lambda v:parse_named(v,True),action="append",default=[],metavar="NAME=PATH")
    args=cli.parse_args()
    lo,hi=RULES["palette_size_range"]
    if not lo<=args.colors<=hi:cli.error(f"--colors must be between {lo} and {hi}.")
    if len(args.region)+len(args.region_mask)>8 or len(args.reference_region)+len(args.reference_region_mask)>8:cli.error("Use at most eight named regions per image.")
    if (args.mode=="compare")!=(args.reference is not None):cli.error("--reference is required only for compare.")
    if args.mode=="analyze" and (args.reference_subject or args.reference_subject_mask or args.reference_exclude or args.reference_region or args.reference_region_mask):cli.error("Reference region options require compare.")
    try:
        a=analyze(args.input,args.colors,args.subject,args.subject_mask,args.exclude,args.region,args.region_mask)
        if args.mode=="analyze":report={"mode":"analyze","image":a}
        else:
            b=analyze(args.reference,args.colors,args.reference_subject,args.reference_subject_mask,args.reference_exclude,args.reference_region,args.reference_region_mask)
            common=[name for name in a["regions"] if name in b["regions"]]
            report={"mode":"compare","image":a,"reference":b,
                    "comparison":{name:relationship(a["regions"][name],b["regions"][name]) for name in common},
                    "note":"Common names do not prove equivalent content. Nearest-color distance is not transport, quality, or style match; visually confirm regional correspondence."}
        print(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2))
    except (ValueError,OSError,Image.DecompressionBombWarning,Image.DecompressionBombError) as err:
        print(f"photo-color-harmony: {err}",file=sys.stderr);return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
