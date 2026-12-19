//! Lucky Pouch shares the existing successful-use and goods-parameter hooks.
use crate::{ptr,read_ptr,has_effect};
use std::cell::Cell;
pub const OWNER:i32=8848600;
#[repr(C,align(16))]struct Row([u8;0xe0]);
#[derive(Clone,Copy,Default)]struct Scope{good:i32,row:usize}
thread_local!{static CURRENT:Cell<Scope>=const{Cell::new(Scope{good:-1,row:0})};}
pub struct Guard{old:Scope,_row:Option<Box<Row>>}
impl Drop for Guard{fn drop(&mut self){CURRENT.with(|s|s.set(self.old));}}
#[cfg(test)]thread_local!{static ROLL:Cell<Option<usize>>=const{Cell::new(None)};}
#[cfg(test)]pub fn test_roll(value:usize){ROLL.with(|s|s.set(Some(value)));}
fn roll()->Option<usize>{
 #[cfg(test)]if let Some(value)=ROLL.with(|s|s.take()){return Some(value);}
 crate::random_index(100)
}
pub unsafe fn begin(actor:usize,good:*const i32,index:i32,base:usize)->Guard{
 let old=CURRENT.with(|s|s.replace(Scope::default()));let mut guard=Guard{old,_row:None};
 if actor==0||good.is_null()||index<0||!crate::ACTIVE.load(std::sync::atomic::Ordering::Acquire)||!crate::is_local(actor,base)||!has_effect(actor,OWNER,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){return guard;}
 let encoded=ptr::read_unaligned(good)as u32;let id=(encoded&0x0fff_ffff)as i32;
 if encoded>>28!=4||id<=0||(1000..=1025).contains(&id){return guard;}
 // Ironjar already free under Metallization must not consume a Pouch draw.
 if id==crate::metal::GOOD&&has_effect(actor,crate::metal::OWNER,base){return guard;}
 let getter:unsafe extern "system" fn(usize,i32)->usize=std::mem::transmute(base+crate::wraith::PARAM_RVA);
 let mut reference=[0usize;2];getter(reference.as_mut_ptr()as usize,id);let row=reference[1];
 // The original 1F12B0 boundary tests the high isConsume bit at +48.
 if row==0||ptr::read((row+0x48)as*const u8)&0x80==0{return guard;}
 let data=read_ptr(actor+0x5a0);if data==0{return guard;}
 let root=data+0x1d8;let select:unsafe extern "system" fn(usize,usize,i32)->usize=std::mem::transmute(base+0x1f5a20);
 let quantity:unsafe extern "system" fn(usize,i32)->u32=std::mem::transmute(base+0x1f5ca0);let mut selected=[-1i32;2];select(root,selected.as_mut_ptr()as usize,index);
 if selected[0]as u32!=encoded||quantity(root,index)==0{return guard;}
 if !roll().is_some_and(|n|n<40){return guard;}
 let mut copy=Box::new(Row(ptr::read_unaligned(row as*const[u8;0xe0])));copy.0[0x48]&=0x7f;
 CURRENT.with(|s|s.set(Scope{good:id,row:copy.0.as_ptr()as usize}));guard._row=Some(copy);guard
}
pub unsafe fn parameter(out:usize,id:i32){let s=CURRENT.with(Cell::get);if out!=0&&s.row!=0&&s.good==id{ptr::write_unaligned((out+8)as*mut usize,s.row);}}
