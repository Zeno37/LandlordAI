"""A local read-only advisor. No input is ever sent to the game."""
import ctypes
from ctypes import wintypes
import json
import math
import os
import time
import traceback
import sys


def _need(text):
    """Python too old or without tkinter: say so in a message box (pythonw.exe has no console)."""
    if sys.stderr:
        print(text, file=sys.stderr)
    ctypes.windll.user32.MessageBoxW(None, text, '手玩顾问', 0x10)
    raise SystemExit(1)


if sys.version_info < (3, 9):
    _need(f'手玩顾问需要 Python 3.9 或更新的版本，现在用的是 Python {sys.version.split()[0]}。\n'
          '请到 https://www.python.org/downloads/ 安装新版 Python，详见本文件夹里的 00-先看这里.txt。')
try:
    import tkinter
except ImportError:
    _need('这个 Python 缺少 tkinter（显示窗口用的组件）。请重新运行 Python 安装程序，选 Modify（修改），'
          '勾上 "tcl/tk and IDLE"；或者到 https://www.python.org/downloads/ 装一个新的 Python。'
          '详见本文件夹里的 00-先看这里.txt。')
import tkinter as tk
from tkinter import font, messagebox
from manual import Feed, action, hint, cn, add, save, DATA, get_model
import fast_policy

# The window's message when an AI program could not run, failed or took over 60 s (fast_policy.EngineError,
# EngineTimeout), and the three numbered lines under it.
ENGINE_TIPS={'AI 计算超时（电脑较慢）':('点右上角 × 关掉顾问','改用 02 开头的那个文件打开','30 秒后自动重试，按 F5 立即重试'),
             'AI 计算程序没能运行':('杀毒软件可能拦了 .exe 文件','在杀毒软件里允许或恢复它们','30 秒后自动重试，按 F5 立即重试')}
def engine_note(exc):
    if isinstance(exc,fast_policy.EngineTimeout):return 'AI 计算超时（电脑较慢）'
    if isinstance(exc,fast_policy.EngineError):return 'AI 计算程序没能运行'
    return None

BG = '#0e2226'
CARD = '#183338'
EDGE = '#29454a'
MINT = '#8cf0c4'
ACTIVE = '#1d4943'
TEXT = '#f2f7ee'
MUTED = '#abc5c5'
GOLD = '#ffd280'
CORAL = '#ffa590'
W = 352
PHASE = {'symbol':'符号', 'item':'物品', 'essence':'精华', 'manage':'转前', 'rent':'交租'}
REASON = {
    'dice':'骰子增加赌徒兑现的机会',
    'rescue':'优先补足本期租金',
    'cash':'本期可提前取得收益',
    'coffee':'额外转数有助于筹租',
    'slow':'收益可能赶不上本期交租',
    'crowding':'新符号会挤占其他符号的上盘机会',
}

def num(v):
    return type(v) in (int,float) and math.isfinite(v)

def prob_text(p):
    if p < .01:
        return '<1%'
    if p > .99:
        return '>99%'
    return f'{p:.0%}'

def boss_phase(record):
    o=record['view']['observation']
    f=(record.get('context') or {}).get('forecast') or {}
    return o.get('boss',False) or o.get('paid',0)>=12 or f.get('boss',False)

def boss_cash(record):
    """A rough balance scenario only. Never surface a probability in a boss fight."""
    o=record['view']['observation']
    f=(record.get('context') or {}).get('forecast') or {}
    if (boss_phase(record) and f.get('cash_only') and o['phase']!='rent'
            and record['recommended']['type']!='open' and f.get('days')==o['spins_left']>0
            and type(f.get('samples')) is int and 4<=f['samples']==len(o.get('recent_gross',[])[-8:])
            and num(f.get('net')) and num(f.get('margin'))):
        return f
    return None

def balance_text(margin):
    return '持平' if abs(margin)<.05 else f'{"余" if margin>0 else "缺"} {abs(margin):,.1f} 金'

def projection(record):
    """Only show numeric estimates with a complete, current forecast."""
    o = record['view']['observation']
    f = (record.get('context') or {}).get('forecast') or {}
    n = len(o.get('recent_gross', [])[-8:])
    if o['phase']=='rent' or not o['spins_left']:
        return None, '本期已到交租日，按实际余额判断。'
    if record['recommended']['type']=='open':
        return None, '打开物品包后重新估算。'
    if boss_phase(record):
        return None, '房东战有额外胜负条件，暂停租期预测。'
    if type(f.get('samples')) is int:
        n = min(n,f['samples'])
    if n < 4:
        return None, f'已记录 {n} 转收入，满 4 转后开始估算。'
    if not f:
        return None, '暂无可用预测，请核对当前余额。'
    if not (f.get('ready',True) and f.get('samples')==n and f.get('days')==o['spins_left'] and
            all(num(f.get(k)) for k in ('net','margin','prob')) and 0<=f['prob']<=1):
        return None, '正在同步本期预测。'
    return f, ''

def explanation(record, rows):
    """Use only adjustments actually applied to an observed action."""
    o = record['view']['observation']
    a = record['recommended']
    f = boss_cash(record) or projection(record)[0]
    if f and f['margin']<0 and a.get('name')!='coffee_essence':
        for b in rows:
            if (b.get('name')=='coffee_essence' and num(b.get('cash_ev'))
                    and f['margin']+b['cash_ev']>=0):
                return '筹租可考虑咖啡精华，多出的 2 转预计能补足缺口。'
    for b in rows:
        adjustment = b.get('ev_bonus')
        reason = REASON.get(b.get('reason'))
        if reason and num(adjustment) and abs(adjustment)>=.005:
            target = cn(b['name']) if b.get('name') else action(b)
            if b['type']=='remove' and b.get('name')=='gambler':
                target='移除赌徒'
                reason='移除无法兑现已积累的金币'
            elif b['type']=='take' and b.get('name')=='sand_dollar':
                reason='拿到后还需消耗移除代币才能兑现'
            elif b.get('reason')=='rescue' and adjustment<0:
                reason='预计近期收益低于被挤出的符号'
            return f'{target} {adjustment:+.2f} 分，{reason}。'
    if a.get('name')=='sand_dollar' and a['type']=='take':
        return '沙钱需要移除才可得 10 金，请留意代币余额。'
    return hint(o,a)

def work_area(t):
    area = wintypes.RECT()
    if os.name=='nt' and ctypes.windll.user32.SystemParametersInfoW(48,0,ctypes.byref(area),0):
        return area.left,area.top,area.right,area.bottom
    return 0,0,t.winfo_screenwidth(),t.winfo_screenheight()

class Panel:
    def __init__(self,t,feed,test=False):
        self.t=t
        self.feed=feed
        self.test=test
        self.data=feed.folder
        self.record=self.last=None
        self.pin=not test
        self.folded=False
        self.marked=False
        self.fonts={}
        self.error=None
        self.area=work_area(t)
        x,y,right,bottom=self.area
        self.scale=max(.72,min(t.winfo_fpixels('1i')/96,(bottom-y-66)/560,(right-x-18)/W,2.5))
        px=self.px
        t.title('幸运房东   ·   20 楼手玩顾问   v1.3')
        t.configure(bg=BG)
        t.resizable(False,False)
        t.attributes('-topmost',self.pin)
        t.geometry(f'+{max(0,right-px(W+18))}+{max(0,y+px(32))}')
        bar=tk.Frame(t,bg=BG)
        bar.pack(fill='x',padx=px(14),pady=(px(12),0))
        self.head=tk.Label(bar,bg=BG,fg=MINT,font=self.ft(13,True),bd=0,padx=0)
        self.head.pack(side='left')
        self.fold=self.button(bar,'精简',self.collapse)
        self.pinbtn=self.button(bar,'置顶中' if self.pin else '置顶',self.toggle)
        self.board=tk.Canvas(t,bg=BG,highlightthickness=0,bd=0,width=px(W),height=1)
        self.board.pack(fill='x')
        bottom=tk.Frame(t,bg=BG)
        bottom.pack(fill='x',padx=px(14),pady=(0,px(12)))
        self.switch=self.button(bottom,'锁定起始',self.change)
        self.button(bottom,'记录',self.records)
        self.markbtn=self.button(bottom,'标记本转',self.mark)
        self.status=tk.Label(bottom,bg=BG,fg=MUTED,text='只读建议',font=self.ft(12),bd=0,padx=0)
        self.status.pack(side='left')
        t.protocol('WM_DELETE_WINDOW',self.close)
        t.bind('<Escape>',lambda e:t.iconify())
        t.bind('<F5>',lambda e:self.refresh(True))
        t.bind('<Return>',lambda e:self.mark())
        self.refresh(True)
        if not test:t.after(300,self.tick)

    def px(self,n):
        return round(n*self.scale)

    def ft(self,size,bold=False,latin=False):
        key=(size,bold,latin)
        if key not in self.fonts:
            self.fonts[key]=font.Font(self.t,family='Segoe UI' if latin else 'Microsoft YaHei UI',
                                      size=-self.px(size),weight='bold' if bold else 'normal')
        return self.fonts[key]

    def button(self,p,title,cmd):
        b=tk.Button(p,text=title,command=cmd,bg=CARD,fg=TEXT,activebackground=ACTIVE,
                    activeforeground=MINT,disabledforeground='#6a8787',relief='flat',bd=0,
                    highlightthickness=0,font=self.ft(12),cursor='hand2',padx=self.px(7),pady=self.px(3))
        b.pack(side='right',padx=(self.px(5),0))
        return b

    def text(self,x,y,label,size=13,color=TEXT,bold=False,width=0,align='w',latin=False):
        end=max(10,size-5)
        face=self.ft(size,bold,latin)
        if width>0:
            while size>end and face.measure(label)>self.px(width):
                size-=1
                face=self.ft(size,bold,latin)
            if face.measure(label)>self.px(width):
                while label and face.measure(label+'…')>self.px(width):
                    label=label[:-1]
                label+='…'
        self.board.create_text(self.px(x),self.px(y),text=label,fill=color,font=face,anchor=align)

    def block(self,x,y,w,h,color,r=7):
        # Quadratic corners are scaled with the rest of the panel.
        points=(x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,x+w-r,y+h,
                x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y)
        self.board.create_polygon(*map(self.px,points),fill=color,outline='',smooth=True)

    def line(self,y):
        self.board.create_line(self.px(14),self.px(y),self.px(W-14),self.px(y),fill=EDGE)

    def toggle(self):
        self.pin=not self.pin
        self.t.attributes('-topmost',self.pin)
        self.pinbtn.configure(text='置顶中' if self.pin else '置顶')

    def collapse(self):
        self.folded=not self.folded
        self.fold.configure(text='展开' if self.folded else '精简')
        self.draw(self.last)

    def change(self):
        kind='起始模型' if self.feed.kind=='最新入选' else '最新入选'
        try:
            model,title=get_model(kind,self.feed.folder)
        except (OSError,ValueError,KeyError):
            self.status.configure(text='切换失败',fg=CORAL)
            return
        self.feed.kind=kind
        self.feed.model,self.feed.title=model,title
        if self.feed.key:
            self.feed.key=(*self.feed.key[:2],kind)
        self.feed.last_sig=None
        self.feed.shown=None
        self.switch.configure(text='跟随最新' if kind=='起始模型' else '锁定起始')
        self.refresh(True)

    def records(self):
        try:
            self.data.mkdir(exist_ok=True,parents=True)
            os.startfile(self.data)
        except OSError:
            self.status.configure(text='目录不可用',fg=CORAL)

    def mark(self):
        if self.record is None or self.marked:return
        try:
            add(self.data/'标记.jsonl',dict(marked=time.strftime('%Y-%m-%d %H:%M:%S'),**self.record))
        except OSError:
            self.status.configure(text='保存失败',fg=CORAL)
            return
        self.marked=True
        self.markbtn.configure(state='disabled')
        self.status.configure(text='已标记本转',fg=MINT)

    def forecast(self,record,y):
        rough=boss_cash(record)
        if rough:
            self.block(14,y,324,82,CARD)
            self.text(26,y+17,'若仍需交租',13,GOLD,True)
            self.text(325,y+17,'余额粗估',12,MUTED,align='e')
            self.text(26,y+41,f"每转净得约 {rough['net']:,.1f} 金",14,TEXT,True,146)
            self.text(325,y+41,'预计'+balance_text(rough['margin']),14,
                      MINT if rough['margin']>=0 else CORAL,True,146,'e')
            self.text(26,y+65,f"按近 {rough['samples']} 转剔除最高收入估算，未计提前击败房东。",11,MUTED,width=300)
            return y+89,True
        f,why=projection(record)
        if f is None:
            self.block(14,y,324,40,CARD)
            self.text(26,y+20,why,13,MUTED,width=300)
            return y+47,False
        chance=f['prob']
        tone=MINT if chance>=.75 else GOLD if chance>=.40 else CORAL
        margin=f['margin']
        balance=balance_text(margin)
        self.block(14,y,324,116,CARD)
        self.text(26,y+19,'本期交租概率估计',14,TEXT,True)
        self.text(325,y+19,prob_text(chance),19,tone,True,113,'e',True)
        self.block(26,y+37,299,5,EDGE,2)
        if chance>0:self.block(26,y+37,max(4,299*chance),5,tone,2)
        self.text(26,y+60,'预计每转净得',12,MUTED)
        self.text(182,y+60,'预计到期余缺',12,MUTED)
        self.text(26,y+80,f"{f['net']:,.1f} 金",16,TEXT,True,144)
        self.text(182,y+80,balance,16,MINT if margin>=0 else CORAL,True,143)
        note=f"按近 {f['samples']} 转和当前库存估算，未计手动兑现。"
        self.text(26,y+102,note,11,MUTED,width=300)
        return y+124,True

    def table(self,r,y,forecast_ok):
        o=r['view']['observation']
        count=len(o['offers'])
        a=r['recommended']
        limit=3 if o['phase']=='manage' else 5
        def same(b):return (b['type'],b['slot'])==(a['type'],a['slot'])
        options=sorted(r['scores'],key=lambda b:(not same(b),-(b['score'] or 0)))
        rows=options[:limit]
        show_cash=forecast_ok and any(num(b.get('cash_ev')) for b in rows)
        if rows:
            caption='当前可选动作' if len(rows)==len(options) else f"前 {limit} 项  /  共 {len(options)} 项"
            self.text(24,y+13,caption,12,MUTED)
            if show_cash:self.text(250,y+13,'本期预计增量',12,MUTED,align='e')
            self.text(326,y+13,'策略分',12,MUTED,align='e')
            y+=27
        for b in rows:
            best=same(b)
            if best:self.block(14,y,324,28,ACTIVE)
            color=MINT if best else TEXT
            self.text(24,y+14,action(b,count),13,color,best,139 if show_cash else 223)
            if show_cash:
                val=b.get('cash_ev')
                s=f'{val:+,.1f} 金' if num(val) else '—'
                self.text(250,y+14,s,12,GOLD if num(val) else MUTED,False,82,'e')
            if num(b['score']):
                self.text(326,y+14,f"{b['score']:+.2f}",14,color,best,67,'e',True)
            y+=28
        if rows:y+=4
        note=explanation(r,rows)
        self.text(16,y+13,note,12,GOLD if note.startswith('筹租可考虑') else MUTED,width=320)
        return y+32

    def content(self,r):
        v=r['view']
        o=v['observation']
        a=r['recommended']
        boss=boss_phase(r)
        title=f"20 楼   ·   {v['turn']} 转   ·   {PHASE[o['phase']]}"
        tagged=f"#{v['run_id']}   {title}"
        self.head.configure(text=tagged if self.ft(13,True).measure(tagged)<self.px(196) else title)
        self.text(14,24,action(a,len(o['offers'])),23,MINT,True,324)
        c=o['coins'];due=o['rent_amount'];left=o['spins_left']
        msg=f'还剩 {left} 转' if left else '本期到期'
        self.text(14,53,f'余额 {c:,} / {due:,} 金',14,TEXT,True,207)
        self.text(338,53,msg,13,GOLD,True,108,'e')
        if self.folded:
            f,why=projection(r)
            rough=boss_cash(r)
            if rough:
                summary='房东战   ·   若仍需交租，预计'+balance_text(rough['margin'])
            elif f:
                summary=f"本期交租概率 {prob_text(f['prob'])}   ·   每转净得约 {f['net']:,.1f} 金"
            else:summary=why
            self.text(14,77,summary,12,MUTED,width=324)
            return 96
        line=f"库存 {len(o['symbols'])}   ·   重投 {o['reroll_tokens']}   ·   移除 {o['removal_tokens']}   ·   精华 {o['essence_tokens']}"
        self.text(14,77,line,12,MUTED,width=324)
        y=96
        if boss:
            msg=f"房东战   ·   剩余体力 {o['hp']:,}" if 'hp' in o and o.get('hp_known',True) else '房东战'
            self.text(14,y+6,msg,13,GOLD,True,320)
            y+=23
        y,ok=self.forecast(r,y)
        return self.table(r,y,ok)

    def waiting(self,msg):
        self.head.configure(text='20 楼   ·   手玩顾问')
        self.text(14,26,msg,19,TEXT,True,324)
        if self.folded:return 56
        tips=ENGINE_TIPS.get(msg)
        self.text(14,54,'详见 runs\\advisor\\最近异常.txt' if tips else '等待本机原版存档与日志同步',13,MUTED,width=324)
        self.block(14,79,324,105,CARD)
        for i,label in enumerate(tips or ('启动《幸运房东》，进入常规 20 楼','转动一次，停在候选界面','按建议核对名称，由你操作游戏')):
            self.text(27,101+30*i,str(i+1).zfill(2),13,MINT,True,latin=True)
            self.text(60,101+30*i,label,13,TEXT,width=263)
        self.text(14,207,'自动读取当前对局，可按 F5 刷新。',12,MUTED,width=324)
        return 228

    def draw(self,r):
        if r!=self.last:self.marked=False
        self.last=r
        self.record=None if isinstance(r,str) else r
        self.markbtn.configure(state='disabled' if self.marked or not self.record else 'normal')
        self.status.configure(text='已标记本转' if self.marked else '本机只读',fg=MINT if self.marked else MUTED)
        self.board.delete('all')
        y=self.waiting(r) if isinstance(r,str) else self.content(r)
        if not self.folded:
            self.line(y)
            self.text(14,y+18,self.feed.title,12,MUTED,width=212)
            self.text(338,y+18,'起始' if self.feed.kind=='起始模型' else '自动选模',12,MUTED,align='e')
            y+=36
        self.board.configure(height=self.px(y))
        self.t.update_idletasks()
        height=self.t.winfo_reqheight()
        width=self.px(W)
        size=f'{width}x{height}'
        # A compact panel may have been moved near the bottom of the screen.
        # Keep an expanding window inside the monitor's work area.
        l,t,rgt,b=self.area
        x=self.t.winfo_x();top=self.t.winfo_y()
        if l<=x<rgt and t<=top<b and top+height+self.px(36)>b:
            size+=f'+{max(0,x)}+{max(t+2,b-height-self.px(36))}'
        self.t.geometry(size)
        if not self.test:
            save(self.data/'窗口状态.json',dict(time=time.strftime('%Y-%m-%d %H:%M:%S'),pid=os.getpid(),
                 model=self.feed.title,status=r if isinstance(r,str) else action(r['recommended'],len(r['view']['observation']['offers'])),
                 height=height,width=width))

    def refresh(self,force=False):
        # After an AI program failure, retry every 30 s (at once on F5) instead of every 300 ms.
        if not force and time.time()<getattr(self,'hold',0):return
        try:
            record=self.feed.poll(force)
            if record is not None and (force or record!=self.last):self.draw(record)
            self.error=None;self.hold=0
        except Exception as exc:
            if self.test:raise
            # Never leave stale advice on screen when a read fails.
            self.feed.last_sig=None
            note=engine_note(exc)
            if note:self.hold=time.time()+30
            msg=note or ('等待存档写入' if isinstance(exc,(OSError,json.JSONDecodeError)) else '等待可识别的局面')
            if self.error!=msg:
                self.error=msg
                try:
                    (self.data/'最近异常.txt').write_text(traceback.format_exc(),'utf8')
                    self.draw(msg)
                except OSError:
                    self.status.configure(text='记录不可用',fg=CORAL)

    def tick(self):
        self.refresh()
        self.t.after(300,self.tick)

    def close(self):
        try:
            if not self.test:save(self.data/'窗口状态.json',dict(status='窗口已关闭',pid=os.getpid()))
        finally:
            self.t.destroy()

def main():
    if os.name=='nt':
        ctypes.windll.user32.SetProcessDPIAware()
        create=ctypes.windll.kernel32.CreateMutexW
        create.restype=wintypes.HANDLE
        create.argtypes=(ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR)
        mutex=create(None,False,'Local\\LandlordManualAdvisor08')
        if mutex and ctypes.windll.kernel32.GetLastError()==183:
            messagebox.showinfo('手玩顾问','顾问已在运行，可用 Alt+Tab 切回窗口。')
            return
    t=tk.Tk()
    try:
        panel=Panel(t,Feed())
        t.mainloop()
    except Exception as exc:
        t.withdraw()
        last=traceback.format_exception_only(type(exc),exc)[-1].strip()[:300]
        try:
            DATA.mkdir(parents=True,exist_ok=True)
            (DATA/'最近异常.txt').write_text(traceback.format_exc(),'utf8')
            note='启动失败，请查看 runs/advisor/最近异常.txt。'
        except OSError:
            note='启动失败，而且本文件夹不能写入。请把整个文件夹放到 C:\\LBAL 或 D:\\LBAL 这类普通文件夹再打开。'
        if isinstance(exc,fast_policy.EngineError):
            note+='\n\nAI 计算程序没能运行：杀毒软件可能拦了文件夹里的 .exe，请在杀毒软件里允许或恢复它们。'
        messagebox.showerror('手玩顾问',note+'\n\n'+last,parent=t)
        t.destroy()
        raise

if __name__=='__main__':
    main()

