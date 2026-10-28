//! Self-contained offline `.html` interactive 3D Postcard builder.
//! Decodes & renders the embedded 32-byte `.splat` binary in pure vanilla JS (zero CDN deps)
//! with drag-to-orbit, touch-to-orbit, mobile gyroscope parallax, optional Opus voice greeting,
//! and CALIPER Obsidian Matte presentation.

use serde::{Deserialize, Serialize};

const BASE64_TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

pub fn encode_base64(input: &[u8]) -> String {
    let mut out = String::with_capacity(((input.len() + 2) / 3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(BASE64_TABLE[((n >> 18) & 0x3F) as usize] as char);
        out.push(BASE64_TABLE[((n >> 12) & 0x3F) as usize] as char);
        if chunk.len() > 1 {
            out.push(BASE64_TABLE[((n >> 6) & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(BASE64_TABLE[(n & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}

fn escape_html(raw: &str) -> String {
    raw.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}

pub struct PostcardInput<'a> {
    pub title: &'a str,
    pub subtitle: &'a str,
    pub format_label: &'a str,
    pub splat_bytes: &'a [u8],
    pub opus_audio_bytes: Option<&'a [u8]>,
    pub audio_mime: Option<&'a str>,
    pub c2pa_verified: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct PostcardStats {
    pub total_bytes: usize,
    pub splat_bytes: usize,
    pub has_audio: bool,
    pub within_4mb_budget: bool,
}

pub fn build_html_postcard(input: PostcardInput<'_>) -> (String, PostcardStats) {
    let title = escape_html(input.title);
    let subtitle = escape_html(input.subtitle);
    let fmt = escape_html(input.format_label);
    let splat_b64 = encode_base64(input.splat_bytes);
    let safe_mime = match input.audio_mime.unwrap_or("audio/ogg") {
        "audio/wav" | "audio/x-wav" => "audio/wav",
        "audio/mpeg" => "audio/mpeg",
        _ => "audio/ogg",
    };
    let audio_html = if let Some(audio) = input.opus_audio_bytes {
        let b64 = encode_base64(audio);
        format!(
            r#"<button id="play" type="button">Play voice note</button><audio id="voice" src="data:{safe_mime};base64,{b64}" preload="auto"></audio>"#
        )
    } else {
        String::new()
    };
    let badge = if input.c2pa_verified {
        "Verified live capture"
    } else {
        "Local offline card"
    };
    let manifest_json = format!(
        r#"{{"schema":"parame.postcard.v1","c2pa_verified":{},"format":"{}","splat_bytes":{},"has_audio":{}}}"#,
        input.c2pa_verified,
        fmt.replace('\\', "\\\\").replace('"', "\\\"").replace("</", "<\\/"),
        input.splat_bytes.len(),
        input.opus_audio_bytes.is_some()
    );

    let html = format!(
        r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{title}</title>
<style>
  html,body{{margin:0;height:100%;background:#0B0B0A;color:#F2EFE6;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;overflow:hidden}}
  .card{{position:relative;width:100%;height:100%;display:flex;flex-direction:column;justify-content:flex-end;padding:24px;box-sizing:border-box}}
  canvas{{position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:grab}}
  canvas:active{{cursor:grabbing}}
  .meta{{position:relative;z-index:2;max-width:420px;pointer-events:none}}
  .meta button{{pointer-events:auto}}
  h1{{margin:0;font-size:22px;letter-spacing:-0.02em}}
  p{{margin:4px 0 12px;font-size:13px;color:#A3A096}}
  .row{{display:flex;align-items:center;gap:12px;flex-wrap:wrap}}
  button{{border:0;border-radius:10px;background:#FF4A1C;color:#0B0B0A;font-weight:600;padding:10px 14px;cursor:pointer}}
  span.trust{{font-size:11px;color:#78C864}}
  span.hint{{font-size:11px;color:#8A877D}}
</style>
</head>
<body>
<div class="card">
  <canvas id="c"></canvas>
  <div class="meta">
    <h1>{title}</h1>
    <p>{subtitle} · {fmt}</p>
    <div class="row">{audio_html}<span class="trust">{badge}</span><span class="hint" id="stat">Loading 3D splat…</span></div>
  </div>
</div>
<script id="c2pa-manifest" type="application/json">{manifest_json}</script>
<script id="splat-data" type="application/octet-stream">{splat_b64}</script>
<script>
(()=>{{
  const c=document.getElementById('c'),ctx=c.getContext('2d'),stat=document.getElementById('stat');
  const raw=document.getElementById('splat-data').textContent.trim();
  const pts=[];
  let mx=0,my=0,mz=0,maxR=0.05;
  if(raw.length>0){{
    const bin=atob(raw);
    const bytes=new Uint8Array(bin.length);
    for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
    const dv=new DataView(bytes.buffer);
    const count=Math.floor(bytes.length/32);
    const stride=Math.max(1,Math.floor(count/4500));
    for(let i=0;i<count;i+=stride){{
      const off=i*32;
      const x=dv.getFloat32(off,true),y=dv.getFloat32(off+4,true),z=dv.getFloat32(off+8,true);
      if(!Number.isFinite(x)||!Number.isFinite(y)||!Number.isFinite(z))continue;
      const r=dv.getUint8(off+24),g=dv.getUint8(off+25),b=dv.getUint8(off+26),a=dv.getUint8(off+27);
      pts.push({{x,y,z,r,g,b,a:a/255}});
      mx+=x;my+=y;mz+=z;
    }}
    if(pts.length>0){{
      mx/=pts.length;my/=pts.length;mz/=pts.length;
      for(const p of pts){{
        p.x-=mx;p.y-=my;p.z-=mz;
        const d=Math.hypot(p.x,p.y,p.z);
        if(d>maxR)maxR=d;
      }}
    }}
    stat.textContent=pts.length>0?(pts.length+' pts · Drag or tilt'):'No valid splat data';
  }}else{{
    stat.textContent='Empty postcard';
  }}
  let yaw=0,pitch=0,tx=0,ty=0,zoom=1,drag=false,lx=0,ly=0;
  c.addEventListener('pointerdown',e=>{{drag=true;lx=e.clientX;ly=e.clientY;c.setPointerCapture(e.pointerId);}});
  window.addEventListener('pointerup',()=>{{drag=false;}});
  window.addEventListener('pointermove',e=>{{
    if(!drag)return;
    tx+=(e.clientX-lx)*0.01;ty=Math.max(-0.8,Math.min(0.8,ty+(e.clientY-ly)*0.008));
    lx=e.clientX;ly=e.clientY;
  }});
  c.addEventListener('wheel',e=>{{e.preventDefault();zoom=Math.max(0.6,Math.min(2.4,zoom*(e.deltaY>0?0.92:1.08)));}},{{passive:false}});
  window.addEventListener('deviceorientation',e=>{{
    if(drag)return;
    if(e.gamma!=null)tx=Math.max(-0.55,Math.min(0.55,e.gamma/45));
    if(e.beta!=null)ty=Math.max(-0.4,Math.min(0.4,(e.beta-45)/60));
  }});
  const btn=document.getElementById('play'),au=document.getElementById('voice');
  let analyser=null,freqBuf=null,speechPulse=0,ripple=0;
  c.addEventListener('dblclick',()=>{{ripple=1;}});
  if(btn&&au){{
    btn.onclick=()=>{{
      try{{
        if(!analyser&&(window.AudioContext||window.webkitAudioContext)){{
          const AC=window.AudioContext||window.webkitAudioContext;
          const ac=new AC();
          const src=ac.createMediaElementSource(au);
          analyser=ac.createAnalyser();analyser.fftSize=64;
          freqBuf=new Uint8Array(analyser.frequencyBinCount);
          src.connect(analyser);analyser.connect(ac.destination);
        }}
      }}catch(_){{}}
      au.play().catch(()=>{{}});
    }};
  }}
  function draw(){{
    const dpr=Math.min(devicePixelRatio||1,2),w=c.clientWidth,h=c.clientHeight;
    if(c.width!==Math.round(w*dpr)||c.height!==Math.round(h*dpr)){{c.width=Math.round(w*dpr);c.height=Math.round(h*dpr);}}
    ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
    if(analyser&&freqBuf&&au&&!au.paused){{
      analyser.getByteFrequencyData(freqBuf);
      let s=0;for(let k=0;k<freqBuf.length;k++)s+=freqBuf[k];
      speechPulse=speechPulse*0.65+(s/(freqBuf.length*255))*0.35;
    }}else{{speechPulse*=0.90;}}
    ripple*=0.92;
    if(!drag)tx+=0.003;
    yaw+=(tx-yaw)*0.08;pitch+=(ty-pitch)*0.08;
    const pulseScale=1+speechPulse*0.14+ripple*0.08;
    const cx=w*0.5,cy=h*0.44-speechPulse*10,sc=Math.min(w,h)*0.38*zoom*pulseScale/maxR;
    const cyw=Math.cos(yaw),syw=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);
    const g=ctx.createRadialGradient(cx,cy,20,cx,cy,Math.min(w,h)*0.55);
    g.addColorStop(0,'rgba(200,162,122,0.22)');g.addColorStop(1,'rgba(11,11,10,0)');
    ctx.fillStyle=g;ctx.fillRect(0,0,w,h);
    if(pts.length>0){{
      const proj=new Array(pts.length);
      for(let i=0;i<pts.length;i++){{
        const p=pts[i];
        const x1=p.x*cyw-p.z*syw,z1=p.x*syw+p.z*cyw;
        const y2=p.y*cp-z1*sp,z2=p.y*sp+z1*cp;
        const depth=2.8/(2.8-z2/maxR);
        proj[i]={{sx:cx+x1*sc*depth,sy:cy-y2*sc*depth,z:z2,d:depth,p}};
      }}
      proj.sort((a,b)=>a.z-b.z);
      const base=Math.max(2.2,Math.min(5.2,Math.min(w,h)/150));
      for(let i=0;i<proj.length;i++){{
        const q=proj[i],p=q.p,r=base*q.d;
        ctx.fillStyle=`rgba(${{p.r}},${{p.g}},${{p.b}},${{(p.a*0.9).toFixed(2)}})`;
        ctx.beginPath();
        ctx.ellipse(q.sx,q.sy,r*1.12,r*0.92,0,0,Math.PI*2);
        ctx.fill();
      }}
    }}
    requestAnimationFrame(draw);
  }}
  requestAnimationFrame(draw);
}})();
</script>
</body>
</html>
"#
    );

    let total_bytes = html.len();
    let stats = PostcardStats {
        total_bytes,
        splat_bytes: input.splat_bytes.len(),
        has_audio: input.opus_audio_bytes.is_some(),
        within_4mb_budget: total_bytes <= 4 * 1024 * 1024,
    };
    (html, stats)
}
