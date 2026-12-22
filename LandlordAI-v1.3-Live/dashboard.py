"""Local, read-only training progress viewer. Only an explicit stop writes a file."""
from pathlib import Path
import json
import math
import os
import time
import tkinter as tk
from tkinter import font

RUN = Path(__file__).resolve().parent / "runs/main"
BG, PAPER, INK, MUTED = "#f1f4f1", "#ffffff", "#112e30", "#50696b"
LINE, TEAL, GOLD, SLATE = "#d9e3e0", "#00745f", "#b4670b", "#4c648a"
FONT = "Microsoft YaHei UI"
STATUS = {
    "running": ("训练中", TEAL), "testing": ("评测中", SLATE),
    "paused": ("已暂停", GOLD), "done": ("已完成", TEAL),
    "failed": ("运行异常", "#b43434"), "empty": ("待启动", MUTED),
}


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def ratio(x):
    return number(x) and 0 <= x <= 1


def pct(x):
    return f"{x:.2%}" if ratio(x) else "—"


def integer(x):
    return f"{x:,.0f}" if number(x) else "—"


def duration(x):
    if not number(x) or x < 0:
        return "—"
    h, r = divmod(int(x), 3600)
    return f"{h:02d}:{r//60:02d}:{r%60:02d}"


def load(path):
    with path.open(encoding="utf-8-sig") as f:
        out = json.load(f)
    if not isinstance(out, dict):
        raise ValueError("状态文件格式有误")
    return out


def history(path, limit=500, *, previous=(), offset=0):
    # Only read appended bytes in steady state, including the prior line if it
    # straddled a poll. On the first poll, read backwards in bounded blocks.
    with path.open("rb") as f:
        end = f.seek(0, 2)
        if previous and 0 < offset < end and end-offset < 350_000:
            start=max(0,offset-4096)
            f.seek(start)
            block=f.read(end-start)
            result={row["generation"]:row for row in previous}
        else:
            start,end_limit=end,max(0,end-1024*1024)
            chunks=[]
            breaks=0
            while start>end_limit and breaks < limit+2:
                size=min(65536,start-end_limit)
                start-=size
                f.seek(start)
                chunks.append(f.read(size))
                breaks+=chunks[-1].count(b"\n")
            block=b"".join(reversed(chunks))
            result={}
        lines=block.splitlines()
        if start:
            lines=lines[1:]
    for line in lines[-limit-1:]:
        try:
            row = json.loads(line)
            if (isinstance(row, dict) and number(row.get("generation"))
                    and ratio(row.get("baseline")) and ratio(row.get("candidate"))):
                result[row["generation"]] = row
        except (UnicodeError, ValueError):
            continue
    return [result[k] for k in sorted(result)[-limit:]]


def timed(p):
    return p.get("total") is None and number(p.get("duration_seconds")) and p["duration_seconds"]>0


def trainer_unlocked(folder):
    # Windows enforces run.writer's exclusive byte-0 lock even beyond EOF.
    # Read only: taking a probe lock could block a trainer starting concurrently.
    if os.name != "nt":
        return False
    try:
        with (folder / "session.lock").open("rb", buffering=0) as f:
            f.read(1)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        # Lock violation or unknown access error. Neither proves the writer exited.
        return False


class Dashboard:
    def __init__(self, root, folder=RUN):
        self.root, self.folder = root, folder
        root.title("幸运房东 AI    ·    v0.8  20 楼训练监看")
        root.geometry(f"{min(1040,root.winfo_screenwidth()-36)}x{min(748,root.winfo_screenheight()-98)}")
        root.minsize(780, 590)
        root.configure(bg=BG)
        self.cv = tk.Canvas(root, bg=BG, bd=0, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.stop = tk.Button(root, text="保存后停止", font=(FONT, -14, "bold"),
                              borderwidth=0, bg="#255658", fg="white",
                              disabledforeground="#9fbcba", activebackground="#337574",
                              activeforeground="white", relief="flat", command=self.request_stop)
        self.progress, self.rows, self.report = {}, [], {}
        self.final, self.review, self.interim = {}, {}, False
        self.marks, self.fonts = {}, {}
        self.errors, self.error, self.stop_pending = [], "", False
        self.interrupted = False
        self.view_data = None
        self.cv.bind("<Configure>", self.draw)
        root.bind("<F5>", self.refresh)
        self.poll()

    def poll(self):
        self.refresh()
        self.root.after(1000, self.poll)

    def refresh(self, event=None):
        self.errors = []
        for filename, attr in [("progress.json","progress"), ("history.jsonl","rows"),
                               ("report.json","final"), ("review.json","review")]:
            p = self.folder / filename
            try:
                st = p.stat()
                mark = st.st_mtime_ns, st.st_size, st.st_ino
                if mark != self.marks.get(filename):
                    if attr=="rows":
                        old=self.marks.get(filename)
                        offset=old[1] if old and old[2]==mark[2] else 0
                        self.rows=history(p,previous=self.rows,offset=offset)
                    else:
                        setattr(self, attr, load(p))
                    self.marks[filename] = mark
            except FileNotFoundError:
                self.marks.pop(filename, None)
                setattr(self, attr, [] if attr=="rows" else {})
            except (OSError, ValueError):
                self.errors.append(filename)
        g1,g2=self.final.get("generation"),self.review.get("generation")
        self.interim=bool(self.review and (not self.final or
                          (number(g2) and (not number(g1) or g2>g1))))
        self.report=self.review if self.interim else self.final
        self.stop_pending = (self.folder / "STOP").exists()
        mark = self.marks.get("progress.json")
        self.interrupted = bool(mark and "progress.json" not in self.errors
                                and self.progress.get("state") in ("running", "testing")
                                and time.time() - mark[0]/1e9 > 5
                                and trainer_unlocked(self.folder))
        signature = (tuple(self.marks.items()), tuple(self.errors), self.error,
                     self.stop_pending, self.interrupted, self.stale(), self.remaining())
        if self.view_data != signature:
            self.view_data = signature
            self.draw()

    def remaining(self):
        p=self.progress
        if not timed(p) or not number(p.get("remaining_seconds")):
            return None
        mark=self.marks.get("progress.json")
        elapsed=0
        if mark and p.get("state")=="running" and not self.interrupted and not self.stale():
            elapsed=max(0,int(time.time()-mark[0]/1e9))
        return max(0,min(p["duration_seconds"],math.ceil(p["remaining_seconds"]-elapsed)))

    def stale(self):
        mark = self.marks.get("progress.json")
        return bool(mark and self.progress.get("state") in ("running","testing")
                    and time.time() - mark[0]/1e9 > 300)

    def request_stop(self):
        self.refresh()
        if self.progress.get("state")!="running" or self.stop_pending or self.interrupted:
            return
        self.error = ""
        try:
            with (self.folder / "STOP").open("xb"):
                pass
        except FileExistsError:
            pass
        except OSError:
            self.error = "未能写入停止请求，请检查目录权限。"
        self.refresh()

    def text(self, x, y, value, size=14, color=INK, bold=False, limit=None, anchor="w"):
        key = size, bold
        if key not in self.fonts:
            self.fonts[key] = font.Font(self.root, family=FONT, size=-size, weight="bold" if bold else "normal")
        face = self.fonts[key]
        value = " ".join(str(value).split())
        if limit and face.measure(value)>limit:
            low, high = 0, len(value)
            while low<high:
                mid = (low+high+1)//2
                if face.measure(value[:mid]+"…")<=limit:
                    low = mid
                else:
                    high = mid-1
            value = value[:low]+"…"
        self.cv.create_text(x,y,text=value,font=face,fill=color,anchor=anchor)

    def box(self, x, y, right, bottom, color=PAPER, border=LINE):
        self.cv.create_rectangle(x,y,right,bottom,fill=color,outline=border)

    def draw(self, event=None):
        c = self.cv
        w, h = c.winfo_width(), c.winfo_height()
        if w<120 or h<100:
            return
        c.delete("all")
        p = self.progress
        continuous=p.get("mode")=="continuous" and p.get("total") is None
        pad = 24 if w>850 else 16
        active = p.get("state")=="running" and not self.interrupted
        self.stop.configure(text="已请求停止" if active and self.stop_pending else "保存后停止",
                            state=tk.NORMAL if active and not self.stop_pending else tk.DISABLED,
                            cursor="hand2" if active and not self.stop_pending else "")
        self.stop.place(x=w-pad-121,y=17,width=121,height=36)
        self.box(0,0,w,70,INK,INK)
        self.text(pad,25,"幸运房东 AI",21,"white",True)
        self.text(pad,50,"v0.8   /   20 楼离线模拟",13,"#b3d5cd")
        if timed(p) or continuous:
            deadline="持续训练   ·   手动停止" if continuous else "计划截止  "+str(p.get("scheduled_end") or "—")
            self.text(pad+182,25,deadline,14,"white",True,
                      limit=w-2*pad-472)
            awake="已申请保持唤醒" if p.get("awake") else "未申请保持唤醒"
            if not active:
                awake="持续模式" if continuous else "按时长运行"
            details=awake if continuous else "本次时长  "+duration(p["duration_seconds"])+"   ·   "+awake
            self.text(pad+182,50,details,
                      13,"#b3d5cd",limit=w-2*pad-472)
        self.text(w-pad-143,35,"训练时请保留控制台",13,"#c5dbd4",anchor="e")
        title, tint = STATUS.get(str(p.get("state","empty")),("状态未知",MUTED))
        if self.interrupted:
            title, tint = "已中断，可继续", GOLD
        elif self.stale():
            title, tint = "更新延迟", GOLD
        c.create_oval(pad,87,pad+10,97,fill=tint,outline="")
        self.text(pad+18,92,title,15,tint,True)
        note = p.get("note") or "仅统计离线模拟，实际通关率需在原版独立检验。"
        if not p:
            note = "双击 08 可训练 8 小时，双击 01 可按代数训练。本面板会自动刷新。"
        if self.interrupted:
            note = "双击 08 从断点再训练 8 小时，或双击 01 按代数继续。"
        elif self.stale():
            note = "超过 5 分钟未更新，请查看训练窗口。"
        if active and self.stop_pending:
            note = "等待训练器处理停止请求，期间保留当前显示。"
        if self.errors:
            note = "正在重试读取 " + "、".join(self.errors)
        note_x = 144 if self.interrupted else 97
        self.text(pad+note_x,92,self.error or note,13,MUTED,limit=w-2*pad-note_x)

        left,right=pad,w-pad
        width=right-left
        self.box(left,113,right,223)
        gen,total=p.get("generation"),p.get("total")
        speed=p.get("speed")
        fields=[("代数",integer(gen)+" / "+integer(total)),("累计模拟局数 · 含验证",integer(p.get("episodes"))),
                ("均速 · 局/秒",f"{speed:,.1f}" if number(speed) else "—"),("训练计算用时",duration(p.get("seconds")))]
        ratio_done=max(0,min(1,gen/total)) if number(gen) and number(total) and total>0 else 0
        if timed(p):
            left_seconds=self.remaining()
            ratio_done=1-left_seconds/p["duration_seconds"] if left_seconds is not None else 0
            fields[0]=("当前代数",integer(gen))
            fields[3]=("上次记录的剩余时间" if self.interrupted else "剩余时间",duration(left_seconds))
        elif continuous:
            fields[0]=("当前代数",integer(gen))
        for i,(label,value) in enumerate(fields):
            x=left+width*i/4
            if i:c.create_line(x,129,x,182,fill=LINE)
            self.text(x+17,140,label,13,MUTED)
            self.text(x+17,170,value,23 if w>900 else 20,TEAL if i==2 else INK,True,limit=width/4-24)
        if not continuous:
            self.box(left+17,197,right-17,205,"#e8edeb","")
        else:
            self.text(left+17,202,"本次未设置代数或时长上限。",12,MUTED)
        if ratio_done:
            self.box(left+17,197,left+17+(width-34)*ratio_done,205,TEAL,"")

        base_y=238
        bottom=h-186
        split=right-(274 if w>=950 else 236)
        self.box(left,base_y,split-14,bottom)
        self.box(split,base_y,right,bottom)
        self.text(left+16,base_y+24,"最近 500 代验证胜率" if len(self.rows)==500 else "逐代验证胜率",16,INK,True)
        for x,label,color in [(split-179,"原策略",SLATE),(split-103,"候选",TEAL)]:
            c.create_line(x,base_y+25,x+17,base_y+25,fill=color,width=3)
            self.text(x+23,base_y+24,label,12,color,True)
        self.chart(left+15,base_y+49,split-28,bottom-13)
        self.summary(split+16,base_y+24,right-16,bottom)
        self.report_panel(left,bottom+14,right,h-40)
        self.text(left,h-20,"仅为模拟胜率   ·   原版对局单独记录",12,MUTED)
        self.text(right,h-20,"最近更新  "+str(p.get("updated") or "—"),12,MUTED,limit=w//2,anchor="e")

    def summary(self, left, top, right, bottom):
        p=self.progress
        row=p if ratio(p.get("candidate")) and ratio(p.get("baseline")) else (self.rows[-1] if self.rows else {})
        v=p.get("version")
        self.text(left,top,"当前模型",16,INK,True)
        self.text(right,top,"v"+str(v) if number(v) else "—",16,TEAL,True,anchor="e")
        step=(bottom-top-13)/5
        ok=row.get("accepted")
        lines=[("最近验证",("第 "+integer(row.get("generation"))+" 代") if row else "—",INK),
               ("原策略",pct(row.get("baseline")),SLATE),
               ("候选策略",pct(row.get("candidate")),TEAL)]
        if ratio(row.get("candidate")) and ratio(row.get("baseline")):
            lines.append(("胜率变化",f"{100*(row['candidate']-row['baseline']):+.2f} 个百分点",INK))
        else:
            lines.append(("胜率变化","—",MUTED))
        lines.append(("验证结果","采纳候选" if ok is True else "保留原策略" if ok is False else "待验证",
                      TEAL if ok is True else GOLD if ok is False else MUTED))
        for i,(label,value,color) in enumerate(lines,1):
            self.text(left,top+step*i,label,13,MUTED)
            self.text(right,top+step*i,value,14,color,True,anchor="e")

    def chart(self,left,top,right,bottom):
        c=self.cv
        rows=self.rows
        if not rows:
            self.text((left+right)/2,(top+bottom)/2,"完成第一代验证后显示实际曲线",14,MUTED,anchor="center")
            return
        a,b=rows[0]["generation"],rows[-1]["generation"]
        values=[row[k] for row in rows for k in ("candidate","baseline")]
        lo=max(0,math.floor(min(values)*10-0.4)/10)
        hi=min(1,math.ceil(max(values)*10+0.4)/10)
        left+=46;right-=15;top+=4;bottom-=24
        def x(t):
            return (left+right)/2 if b==a else left+(t-a)/(b-a)*(right-left)
        def y(v):
            return bottom-(v-lo)/(hi-lo)*(bottom-top)
        for i in range(3):
            value=lo+i*(hi-lo)/2
            c.create_line(left,y(value),right,y(value),fill=LINE)
            self.text(left-6,y(value),f"{value:.0%}",12,MUTED,anchor="e")
        for key,color in [("baseline",SLATE),("candidate",TEAL)]:
            pts=[(x(row["generation"]),y(row[key])) for row in rows]
            if len(pts)>1:
                c.create_line(*pts,fill=color,width=2)
            for px,py in pts if len(pts)<25 else pts[-1:]:
                c.create_oval(px-2.5,py-2.5,px+2.5,py+2.5,fill=color,outline="")
        for index in sorted({0,len(rows)//2 if len(rows)>4 else 0,len(rows)-1}):
            t=rows[index]["generation"]
            self.text(x(t),bottom+17,"第 "+integer(t)+" 代",12,MUTED,anchor="center")

    def report_panel(self,left,top,right,bottom):
        r=self.report
        self.box(left,top,right,bottom)
        self.text(left+16,top+22,"阶段评测" if self.interim else "留出评测",16,INK,True)
        version=r.get("version")
        label="评测模型 v"+str(version) if number(version) else "等待评测完成"
        if number(r.get("generation")):
            label="第 "+integer(r["generation"])+" 代   ·   "+label
        if number(version) and self.progress and version!=self.progress.get("version"):
            label+="  ·  历史版本"
        self.text(right-16,top+22,label,13,MUTED,anchor="e")
        self.cv.create_line(left+16,top+40,right-16,top+40,fill=LINE)
        span=right-left
        for n,(k,label) in enumerate([("standard","标准条件"),("stress","压力条件")]):
            row=r.get(k) or {}
            y=top+63+32*n
            self.text(left+16,y,label,14,INK,True)
            if not isinstance(row,dict) or not number(row.get("runs")) or row["runs"]<=0:
                self.text(left+span*.23,y,"尚无结果",13,MUTED)
                continue
            self.text(left+span*.23,y,f"{integer(row.get('wins'))} 胜 / {integer(row['runs'])} 局",14,INK)
            self.text(left+span*.54,y,"胜率  "+pct(row.get("rate")),14,TEAL,True)
            self.text(right-16,y,"最长连胜  "+integer(row.get("streak")),14,INK,True,anchor="e")


if __name__=="__main__":
    root=tk.Tk()
    Dashboard(root)
    root.mainloop()
