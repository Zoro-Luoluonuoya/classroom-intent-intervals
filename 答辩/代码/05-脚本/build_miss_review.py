#!/usr/bin/env python3
"""生成 010 / 013 漏检通扫页：逐段可听、可标“这条是不是作答邀请”。

用途：判定这两门课事件数异常（010=0、013=1）是“课程本身没互动”还是“漏检”。

数据源（只读）：
  data/runs/s3_day_001_016_1x_20261111/<course_id>/segments.jsonl
  data/raw/audio_index.csv
产物：data/miss_review_player.html
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "data/runs/s3_day_001_016_1x_20261111"
INDEX = ROOT / "data/raw/audio_index.csv"
OUT = ROOT / "data/miss_review_player.html"
TARGETS = ["010", "013"]

# 疑似“作答邀请”的线索词（中英双语，覆盖 013 的英语课）
CUES = [
    "谁", "哪", "什么", "怎么", "为什么", "多少", "几个", "吗", "呢", "吧",
    "请", "你来", "你说", "来说", "说说", "读一读", "回答", "举手", "起立", "站起来",
    "一起说", "大家", "同学", "对不对", "是不是", "好不好", "行不行",
    "what", "why", "how", "who", "which", "can you", "could you", "anyone",
    "tell me", "guess", "answer", "read", "say",
]


def load_audio() -> dict[str, str]:
    with INDEX.open(encoding="utf-8-sig") as fh:
        return {r["序号"]: (r["课程ID"], r["文件名"]) for r in csv.DictReader(fh)}


def load_segments(course_id: str) -> list[dict]:
    path = RUN / course_id / "segments.jsonl"
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        seg = json.loads(line)
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        rows.append(
            {
                "start": round(seg["start_ms"] / 1000, 2),
                "end": round(seg["end_ms"] / 1000, 2),
                "text": text,
                "susp": any(cue in text.lower() for cue in CUES),
            }
        )
    rows.sort(key=lambda r: r["start"])
    return rows


def build(courses: list[dict]) -> str:
    payload = json.dumps(courses, ensure_ascii=False).replace("</", "<\\/")
    total = sum(len(c["segments"]) for c in courses)
    return TEMPLATE.replace("__DATA__", payload).replace("__TOTAL__", str(total)).replace(
        "__COURSES__", str(len(courses))
    )


TEMPLATE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>010 / 013 漏检通扫</title><style>
:root{--bg:#f6f7f9;--card:#fff;--line:#e4e7ec;--text:#1f2328;--muted:#6b7280;--accent:#2563eb;--ok:#15803d;--warn:#b45309}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14.5px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:18px 18px 80px}
h1{font-size:21px;margin:0 0 6px}.lead{color:var(--muted);font-size:13px;margin:0 0 10px}
.player{position:sticky;top:0;z-index:20;background:rgba(255,255,255,.97);backdrop-filter:blur(8px);border:1px solid var(--line);border-radius:14px;padding:12px 14px;margin:10px 0 14px;box-shadow:0 2px 10px rgba(16,24,40,.06)}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.clock{font-variant-numeric:tabular-nums;font-size:20px;font-weight:650;min-width:104px}
button{font:inherit;cursor:pointer;border:1px solid var(--line);background:#fff;border-radius:9px;padding:5px 10px}button:hover{border-color:#c7ccd6}
.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
audio{width:100%;margin-top:8px;height:36px}.hint{color:var(--muted);font-size:12.5px;margin-top:6px}
.tabs{display:flex;gap:8px;margin:12px 0}.tab{padding:6px 14px;border-radius:20px;border:1px solid var(--line);background:#fff;font-weight:600}
.tab.on{background:var(--accent);border-color:var(--accent);color:#fff}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13.5px}th,td{padding:7px 9px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
th{background:#fafbfc;color:var(--muted);font-weight:600;white-space:nowrap;position:sticky;top:0}
.num{font-variant-numeric:tabular-nums;color:var(--muted);white-space:nowrap}
.t button{border:none;background:#eef4ff;color:var(--accent);font-weight:600;padding:3px 7px;border-radius:7px;font-size:12.5px}
.text{max-width:760px}.text .full{display:none;white-space:pre-wrap}.text.open .full{display:block}.text.open .brief{display:none}
.more{font-size:12px;color:var(--accent);cursor:pointer}
tr.active td{background:#f5f9ff}tr.hit td{background:#f0fdf4}
.mark{border:1px solid var(--line);background:#fff;border-radius:8px;padding:3px 9px;font-weight:600;font-size:12.5px}
.mark.on{background:#dcfce7;border-color:#86efac;color:var(--ok)}
.cue{display:inline-block;font-size:11.5px;color:var(--warn);background:#fff7ed;border-radius:20px;padding:1px 7px;margin-left:6px}
.bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:10px 0}
.pill{background:#eef4ff;color:var(--accent);border-radius:20px;padding:4px 12px;font-weight:600;font-size:13px}
label.chk{font-size:13px;color:var(--muted);display:inline-flex;gap:5px;align-items:center}
code{background:#eef0f3;padding:1px 5px;border-radius:5px}
</style></head><body><div class="wrap">
<h1>010 / 013 漏检通扫（共 __TOTAL__ 段）</h1>
<p class="lead">这两门课事件数异常（010 全课 0 条、013 全课 1 条）。目标只有一个：<b>扫一遍，看有没有被漏掉的“作答邀请”</b>。不需要逐条判 0，只在认为“这是邀请学生回答”时点「标为互动」。</p>
<p class="lead">音频已切成短片段：每段从该段前 1 秒起、最长 12 秒的 WAV（原始 mp4 在预览里无法播放）。若一段没听完，点下一段接着听即可。</p>
<p class="lead">已知：<b>013 是英语课</b>（大量 What/Why/Can you 提问）；<b>010 转写质量差</b>（长句、噪声多）。所以中文规则漏掉它们的邀请，本来就是有可能的。</p>
<div class="player"><div class="row"><div class="clock" id="clock">0:00.0</div>
<button class="primary" id="play">▶ 播放/暂停</button><button data-nudge="-5">−5s</button><button data-nudge="5">+5s</button>
<button data-rate="0.8">0.8×</button><button data-rate="1">1×</button><button data-rate="1.3">1.3×</button><button id="stop">■ 停止</button></div>
<audio id="au" controls preload="metadata"></audio>
<div class="hint">当前：<span id="cur">未选择</span>　空格 播放/暂停，←/→ ±1s，<b>M</b> 标记当前段</div></div>
<div class="tabs" id="tabs"></div>
<div class="bar"><span class="pill" id="prog">已标 0</span><label class="chk"><input type="checkbox" id="only"> 只看疑似段</label><button id="export">⬇ 导出 CSV</button><button id="reset">清空</button><span class="hint">记录存在本机浏览器</span></div>
<div id="host"></div></div><script>const DATA=__DATA__;</script><script>
const au=document.getElementById('au'),clock=document.getElementById('clock'),cur=document.getElementById('cur'),prog=document.getElementById('prog');
const KEY='miss_review_v1';let store=JSON.parse(localStorage.getItem(KEY)||'{}');let autoStop=null,activeKey=null,curCourse=DATA[0].seq,only=false;
function fmt(t){const r=Math.round(Math.max(0,t||0)*10)/10,m=Math.floor(r/60),s=r-m*60;return m+':'+s.toFixed(1).padStart(4,'0');}
function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function keyOf(seq,no){return seq+':'+no;}
function save(){localStorage.setItem(KEY,JSON.stringify(store));count();}
function count(){prog.textContent='已标 '+Object.values(store).filter(v=>v&&v.v===1).length+' 段';}
function play(seq,no){const c=DATA.find(x=>x.seq===seq),r=c.segments.find(x=>x.no===no);activeKey=keyOf(seq,no);autoStop=null;
 cur.textContent=seq+' · '+fmt(r.start)+'–'+fmt(r.end);
 document.querySelectorAll('tr[data-key]').forEach(tr=>tr.classList.toggle('active',tr.dataset.key===activeKey));
 const src='clips/'+seq+'/'+String(no).padStart(3,'0')+'.wav';
 if(au.dataset.src!==src){au.dataset.src=src;au.src=src;au.play().catch(()=>{});}else{au.currentTime=0;au.play().catch(()=>{});}}
function mark(seq,no,on){const k=keyOf(seq,no);store[k]=store[k]||{};store[k].v=on?1:0;if(!on)delete store[k];save();
 const tr=document.querySelector('tr[data-key="'+k+'"]');if(tr){tr.classList.toggle('hit',!!on);const b=tr.querySelector('.mark');b.classList.toggle('on',!!on);b.textContent=on?'✔ 已标':'标为互动';}}
au.addEventListener('timeupdate',()=>{clock.textContent=fmt(au.currentTime);if(autoStop!==null&&au.currentTime>=autoStop){au.pause();autoStop=null;}});
document.getElementById('play').onclick=()=>au.paused?au.play():au.pause();
document.getElementById('stop').onclick=()=>{au.pause();au.currentTime=0;autoStop=null;};
document.querySelectorAll('[data-nudge]').forEach(b=>b.onclick=()=>{au.currentTime=Math.max(0,au.currentTime+Number(b.dataset.nudge));});
document.querySelectorAll('[data-rate]').forEach(b=>b.onclick=()=>{au.playbackRate=Number(b.dataset.rate);});
document.addEventListener('keydown',e=>{const tag=(e.target.tagName||'').toLowerCase();if(tag==='input')return;
 if(e.code==='Space'){e.preventDefault();au.paused?au.play():au.pause();}
 if(e.code==='ArrowLeft'){e.preventDefault();au.currentTime=Math.max(0,au.currentTime-1);}
 if(e.code==='ArrowRight'){e.preventDefault();au.currentTime+=1;}
 if(e.key==='m'||e.key==='M'){if(activeKey){const [s,n]=activeKey.split(':');const on=!(store[activeKey]&&store[activeKey].v===1);mark(s,Number(n),on);}}});
function render(){
 const c=DATA.find(x=>x.seq===curCourse);
 const tabs=document.getElementById('tabs');
 tabs.innerHTML=DATA.map(x=>'<button class="tab '+(x.seq===curCourse?'on':'')+'" data-seq="'+x.seq+'">'+x.seq+' · '+x.segments.length+' 段</button>').join('');
 tabs.querySelectorAll('[data-seq]').forEach(b=>b.onclick=()=>{curCourse=b.dataset.seq;render();});
 const list=c.segments.filter(r=>!only||r.susp);
 let html='<div class="card"><table><thead><tr><th>#</th><th>时间</th><th>原文</th><th>标记</th></tr></thead><tbody>';
 for(const r of list){const k=keyOf(c.seq,r.no),on=store[k]&&store[k].v===1;const brief=r.text.length>150?r.text.slice(0,150)+'…':r.text;
  html+='<tr data-key="'+k+'" class="'+(on?'hit':'')+'"><td class="num">'+r.no+'</td>'
   +'<td class="t"><button data-play="'+r.no+'">▶ '+fmt(r.start)+'</button><div class="num" style="margin-top:3px">'+Math.round(r.end-r.start)+'s</div></td>'
   +'<td class="text" data-text="'+r.no+'"><span class="brief">'+esc(brief)+'</span>'+(r.text.length>150?'<span class="full">'+esc(r.text)+'</span><div class="more" data-more="'+r.no+'">展开</div>':'')+(r.susp?'<span class="cue">疑似</span>':'')+'</td>'
   +'<td><button class="mark '+(on?'on':'')+'" data-mark="'+r.no+'">'+(on?'✔ 已标':'标为互动')+'</button></td></tr>';}
 html+='</tbody></table></div>';document.getElementById('host').innerHTML=html;
 document.querySelectorAll('[data-play]').forEach(b=>b.onclick=()=>play(curCourse,Number(b.dataset.play)));
 document.querySelectorAll('[data-mark]').forEach(b=>b.onclick=()=>{const n=Number(b.dataset.mark),k=keyOf(curCourse,n);mark(curCourse,n,!(store[k]&&store[k].v===1));});
 document.querySelectorAll('[data-more]').forEach(b=>b.onclick=()=>{const box=document.querySelector('[data-text="'+b.dataset.more+'"]');box.classList.toggle('open');b.textContent=box.classList.contains('open')?'收起':'展开';});
 count();}
document.getElementById('only').onchange=e=>{only=e.target.checked;render();};
document.getElementById('reset').onclick=()=>{if(confirm('清空本机标记？')){store={};save();render();}};
document.getElementById('export').onclick=()=>{const head=['seq','no','start_s','end_s','verdict','text'];const lines=[head.join(',')];
 for(const c of DATA){for(const r of c.segments){const k=keyOf(c.seq,r.no);if(!(store[k]&&store[k].v===1))continue;
  lines.push([c.seq,r.no,r.start,r.end,1,'"'+r.text.replace(/"/g,'""')+'"'].join(','));}}
 const blob=new Blob(['\ufeff'+lines.join('\n')],{type:'text/csv;charset=utf-8'});const a=document.createElement('a');
 a.href=URL.createObjectURL(blob);a.download='miss_review_010_013.csv';a.click();};
au.dataset.src='';render();
</script></body></html>"""


def main() -> None:
    audio = load_audio()
    courses = []
    for seq in TARGETS:
        course_id, filename = audio[seq]
        segs = load_segments(course_id)
        for i, seg in enumerate(segs, 1):
            seg["no"] = i
        courses.append({"seq": seq, "course_id": course_id, "audio": f"raw/{filename}", "segments": segs})
        print(f"{seq}: {len(segs)} 段，疑似 {sum(1 for s in segs if s['susp'])} 条")
    OUT.write_text(build(courses), encoding="utf-8")
    print("→", OUT)


if __name__ == "__main__":
    main()
