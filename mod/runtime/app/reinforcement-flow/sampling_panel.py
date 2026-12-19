"""Four snapshots in one workbench tab. Read-only; no automatic upgrade claims."""
import json,queue,threading,datetime
from pathlib import Path
from tkinter import ttk,Text
from capture_items import capture,compare
from sampling_session import accept,analyze,ORDER
class SamplingPanel(ttk.Frame):
 def __init__(self,parent):
  super().__init__(parent,padding=12);self.queue=queue.Queue();self.snapshots={};self.busy=False;self.closed=False
  ttk.Label(self,text='强化接入准备 · 只读采样',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w')
  ttk.Label(self,text='同一把武器：强化前 → 强化后 → 丢弃后 → 重捡后。只操作这一把，避免换场景。此页只读定位，不会自动随机强化；缓存记录不代表背包持有。',wraplength=1000).pack(anchor='w',pady=8)
  bar=ttk.Frame(self);bar.pack(fill='x');self.buttons=[]
  for key,title in zip(ORDER,['强化前','强化后','丢弃后','重捡后']):
   b=ttk.Button(bar,text='记录'+title,command=lambda k=key:self.start(k));b.pack(side='left',padx=4);self.buttons.append(b)
  self.status=ttk.Label(self,text='尚未采样。进入沙盒后使用；不需要改动任何数值。',wraplength=1000);self.status.pack(anchor='w',pady=10)
  self.tree=ttk.Treeview(self,columns=('step','count','matches','changes'),show='headings')
  for k,t in zip(('step','count','matches','changes'),('步骤','武器记录数','疑似词条匹配数','与上一步比较')):self.tree.heading(k,text=t)
  self.tree.pack(fill='both',expand=True)
  self.details=Text(self,height=7,wrap='word',font=('Microsoft YaHei UI',10),state='disabled');self.details.pack(fill='x',pady=6)
  self.tree.bind('<<TreeviewSelect>>',self.show_details)
  self.bind('<Destroy>',self.destroyed);self.after(100,self.poll)
 def show_details(self,event=None):
  selected=self.tree.selection()
  if not selected:return
  snapshot=self.snapshots.get(selected[0],{})
  lines=['目录：'+snapshot.get('catalog_source','旧记录未注明目录'),'以下只是编号匹配候选，不代表已确认持有、品质或词条字段。']
  if snapshot.get('skipped_records'):lines.append(f"本次漏读或不稳定记录 {len(snapshot['skipped_records'])} 条，请重采此步。")
  step=ORDER.index(selected[0])
  if step and ORDER[step-1] in self.snapshots:
   delta=compare(self.snapshots[ORDER[step-1]],snapshot)
   if not delta['comparable']:lines.append(delta['reason'])
   else:
    for change in delta['changed']:
     lines.append(f"变化句柄 {change['handle']:#x}：武器 {change['before_definition']} → {change['after_definition']}；地址{'未变' if change['same_address'] else '变化'}")
     for word in change['changes']:
      lines.append(f"  +{word['offset']:#x}: {word['before']} → {word['after']}")
  for record in snapshot.get('records',[]):
   for match in record.get('possible_affixes',[]):
    lines.append(f"句柄 {record['handle']:#x} · 武器 {record['definition']} · 偏移 +{match['offset']:#x} · {match.get('name','未知')} [{match['value']}]")
  if len(lines)==2:lines.append('未匹配到目录中的词条编号；原始记录仍已保存。')
  self.details.configure(state='normal');self.details.delete('1.0','end');self.details.insert('1.0','\n'.join(lines));self.details.configure(state='disabled')
 def destroyed(self,event):
  if event.widget is self:self.closed=True
 def start(self,key):
  if self.busy:return
  index=ORDER.index(key)
  if index and ORDER[index-1] not in self.snapshots:
   self.status.configure(text='请先记录上一步，以免缺少比较依据。');return
  self.busy=True
  for b in self.buttons:b.configure(state='disabled')
  self.status.configure(text='正在只读采样…')
  threading.Thread(target=self.worker,args=(key,),daemon=True).start()
 def worker(self,key):
  try:
   out=Path(__file__).parent/'observations'/(datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+key+'.json')
   self.queue.put((key,capture(key,out),str(out),None))
  except Exception as exc:self.queue.put((key,None,None,str(exc)))
 def poll(self):
  if self.closed:return
  while not self.queue.empty():
   key,result,path,error=self.queue.get_nowait();self.busy=False
   for b in self.buttons:b.configure(state='normal')
   if error:self.status.configure(text=error);continue
   order=['before','upgraded','dropped','picked'];i=order.index(key);previous=self.snapshots.get(order[i-1]) if i else None
   text='基准记录'
   if previous:
    delta=compare(previous,result);text=(f"变化 {len(delta['changed'])}；消失 {len(delta['missing'])}；出现 {len(delta['appeared'])}" if delta['comparable'] else delta['reason'])
    Path(path).with_suffix('.diff.json').write_text(json.dumps(delta,ensure_ascii=False,indent=2),encoding='utf-8')
   elif i:text='缺少前一步记录'
   for stale in accept(self.snapshots,key,result):
    if self.tree.exists(stale):self.tree.delete(stale)
   self.tree.insert('','end',iid=key,values=(['强化前','强化后','丢弃后','重捡后'][i],len(result['records']),sum(bool(r['possible_affixes']) for r in result['records']),text))
   Path(path).with_suffix('.sequence.json').write_text(json.dumps(analyze(self.snapshots),ensure_ascii=False,indent=2),encoding='utf-8')
   self.tree.selection_set(key);self.show_details()
   self.status.configure(text=('本次有不稳定或漏读记录，请重采当前步骤。' if result.get('skipped_records') else '')+'已保存：'+path+'。重采前一步会清除本轮后续步骤；旧文件保留。匹配仅用于定位。')
  self.after(100,self.poll)

if __name__=='__main__':
 import ctypes,tkinter as tk
 try:ctypes.windll.shcore.SetProcessDpiAwareness(2)
 except (AttributeError,OSError):pass
 root=tk.Tk();root.title('Nightembers · 强化只读采样');root.geometry('1100x500')
 ttk.Style(root).configure('.',font=('Microsoft YaHei UI',10))
 SamplingPanel(root).pack(fill='both',expand=True);root.mainloop()
