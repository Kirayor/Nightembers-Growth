//! Direct-hit rewards share the installed calculator and accepted-contact hooks.
use crate::{has_effect,read_ptr,read_i32,native_actor};
use std::{ptr,sync::Mutex,collections::HashSet};
mod first_light {include!("reward_first_light_data.rs");}
static MARKED:Mutex<Option<HashSet<u64>>>=Mutex::new(None);
pub fn shields(slots:[Option<u16>;6])->usize{slots.into_iter().flatten().filter(|v|matches!(*v,65|67|69)).count()}
#[repr(C)]struct WeaponRef{id:i32,pad:u32,row:usize,base:i32,pad2:u32,reinforce:i32,pad3:u32,reinforce_row:usize,version:u32,pad4:u32}
pub unsafe fn shield_count(actor:usize,base:usize)->usize{
 let data=read_ptr(actor+0x5a0);if data==0{return 0;}
 let lookup:unsafe extern "system" fn(*mut WeaponRef,i32)->usize=std::mem::transmute(base+crate::parry::WEAPON_PARAM_RVA);
 shields(std::array::from_fn(|i|{let id=read_i32(data+0x30c+4*i);if id<0||id==110000{return None;}
  let mut r=WeaponRef{id:-1,pad:0,row:0,base:-1,pad2:0,reinforce:-1,pad3:0,reinforce_row:0,version:0,pad4:0};lookup(&mut r,id);(r.row!=0).then(||ptr::read_unaligned((r.row+0x1a6)as*const u16))
 }))
}
pub unsafe fn armor(actor:usize,hit:usize,base:usize)->f32{
 if !has_effect(actor,8862000,base){return 0.;}
 // The shared calculator sees all five direct HP inputs. DOT settlement does
 // not enter this path. Zero-only/ailment-only records get no artificial hit.
 if !ptr::read_unaligned(hit as*const[f32;5]).iter().any(|v|v.is_finite()&&*v>0.){return 0.;}
 60.*shield_count(actor,base)as f32
}
unsafe fn living(actor:usize)->bool{let s=native_actor::stats(actor);s!=0&&!native_actor::incapacitated(actor,s)}
unsafe fn hostile(a:usize,b:usize,base:usize)->bool{
 if a==0||b==0||a==b||!living(a)||!living(b){return false;}
 let mut row=[0u8;0x82];row[0x81]=1;let reference=[0usize,0,row.as_ptr()as usize];
 let f:unsafe extern "system" fn(usize,usize,usize)->i32=std::mem::transmute(base+crate::reward_morebuff::RELATION_RVA);f(a,b,reference.as_ptr()as usize)!=0
}
pub unsafe fn accepted(target:usize,source:usize,hit:usize,before:i32,base:usize){
 crate::reward_afflictions::accepted(target,source,before,base);
 if source==0||target==0||source==target||hit==0||!crate::is_local(source,base){return;}
 let mark = has_effect(source,8849900,base);
 let charm = has_effect(source,crate::heartstealer::OWNER,base);
 if (!mark && !charm) || has_effect(source,crate::reward_cycle_runtime::RESET,base){return;}
 let stats=native_actor::stats(target);if stats==0||before<=read_i32(stats+0x140)||ptr::read((hit+0x122)as*const u8)!=1||ptr::read((hit+0x124+100/8)as*const u8)&(1<<(100%8))==0{return;}
 // The game has already accepted damage from the local weapon. Use the same
 // cooldown as the source selector so the two notifications produce one mist.
 if charm { crate::heartstealer::pulse(source,crate::heartstealer::PULSE,base); }
 if !mark || !hostile(source,target,base){return;}
 let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);
 // Reapplying the same native row refreshes six seconds; it never stacks.
 if apply(target,8849901,0)!=0{let handle=read_ptr(target+8)as u64;if handle!=0&&handle!=u64::MAX{if let Ok(mut s)=MARKED.lock(){s.get_or_insert_with(HashSet::new).insert(handle);}}}
}
pub fn reduced(damage:i32)->i32{(i64::from(damage.max(0))*9/10)as i32}
pub unsafe fn calculated(module:usize,source:usize,hit:usize,base:usize){
 if module==0||hit==0||source==0||ptr::read((hit+0x2c1)as*const u8)&8!=0{return;}
 let local=crate::is_local(source,base);
 if !local&&native_actor::npc_id(source,base).is_none(){return;}
 let weakened=has_effect(source,8849901,base);
 if !weakened&&!(local&&has_effect(source,8861100,base)&&has_effect(source,8861101,base)){return;}
 let target=read_ptr(module+8);if !hostile(source,target,base){return;}
 if local&&has_effect(source,8861100,base)&&has_effect(source,8861101,base)&&ptr::read((hit+0x122)as*const u8)==1&&read_ptr(hit+0x228)==source&&first_light::ATTACKS.binary_search(&read_i32(hit+0x40)).is_ok(){
  let old=read_i32(hit+0x280);if old>0{ptr::write_unaligned((hit+0x280)as*mut i32,(f64::from(old)*1.2).min(f64::from(i32::MAX))as i32);}
 }
 if !weakened{return;}
 let old=read_i32(hit+0x280);if old>0{ptr::write_unaligned((hit+0x280)as*mut i32,reduced(old));}
}
pub unsafe fn clear(base:usize)->bool{
 let Ok(mut state)=MARKED.lock()else{return false;};let Some(marked)=state.as_mut()else{return true;};
 let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
 marked.retain(|handle|{let actor=native_actor::resolve(base,*handle);if actor==0{return false;}if has_effect(actor,8849901,base){remove(read_ptr(actor+0x190),8849901);}has_effect(actor,8849901,base)});marked.is_empty()
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn six_shield_slots_include_duplicates_and_exclude_crossbows(){assert_eq!(shields([Some(65),Some(65),Some(67),Some(69),Some(71),None]),4);assert_eq!(shields([Some(69);6]),6);assert_eq!(reduced(101),90);assert_eq!(reduced(1),0);assert_eq!(reduced(-1),0);}
}

#[cfg(test)]#[path="reward_contact_tests.rs"]mod callback_tests;
