//! Quality effects share the pinned action state; no second action or recovery.
pub const JUMP:[i32;2]=[99045200,99045201];
pub const PARRY:[i32;3]=[99045210,99045211,99045212];
pub const FAMILIES:[&[i32];8]=[&JUMP,&PARRY,&[8818600,8818700,8818800],&[8847900,8848000],&[8841100,8841200],&[8821700,8821800],&[8821900,8822000],&[8819500,8819600]];
pub fn highest(held:&[bool])->Option<usize>{held.iter().rposition(|v|*v)}
pub fn supersedes(high:i32,low:i32)->bool{FAMILIES.iter().any(|f|match(f.iter().position(|v|*v==high),f.iter().position(|v|*v==low)){(Some(h),Some(l))=>h>l,_=>false})}
pub fn highest_only(held:&mut [bool]){let top=highest(held);for(i,on)in held.iter_mut().enumerate(){*on=top==Some(i);}}
pub fn carrier(owner:i32)->Option<i32>{
 match owner {
    8817200 => Some(99044002),
    8818500 => Some(99044003),
    8818600 => Some(99044004),
    8818700 => Some(99044005),
    8818800 => Some(99044006),
    8819500 => Some(99044008),
    8819600 => Some(99044009),
    8820200 => Some(99044010),
    8821700 => Some(99044011),
    8821800 => Some(99044012),
    8821900 => Some(99044013),
    8822000 => Some(99044014),
    8841000 => Some(99044015),
    8841100 => Some(99044016),
    8841200 => Some(99044017),
    8841600 => Some(99044018),
    8842000 => Some(99044019),
    8845900 => Some(99044022),
    8846000 => Some(99044023),
    8846800 => Some(99044024),
    8846900 => Some(99044025),
    8847000 => Some(99044026),
    8847100 => Some(99044027),
    8847200 => Some(99044028),
    8847400 => Some(99044029),
    8847500 => Some(99044030),
    8847900 => Some(99044031),
    8848000 => Some(99044032),
    8848500 => Some(99044033),
    8848600 => Some(99044034),
    8849200 => Some(99044035),
    8849900 => Some(99044036),
    8860600 => Some(99044037),
    8861100 => Some(99044038),
    8861500 => Some(99044039),
    8861600 => Some(99044040),
    8862000 => Some(99044041),
    8870100 => Some(99044043),
    95000100 => Some(99044047),
    95000400 => Some(99044049),
    95000500 => Some(99044050),
    95000600 => Some(99044051),
    95000700 => Some(99044052),
    95000800 => Some(99044053),
    95000900 => Some(99044054),
    95001100 => Some(99044055),
    95001200 => Some(99044056),
    95001400 => Some(99044057),
    95001500 => Some(99044058),
    95001800 => Some(99044059),
    95002000 => Some(99044060),
    95002100 => Some(99044061),
    95002200 => Some(99044062),
    95002500 => Some(99044068),
    95002700 => Some(99044069),
    95003000 => Some(99044070),
    95003100 => Some(99044071),
    95003400 => Some(99044072),
    95003500 => Some(99044073),
    95003600 => Some(99044074),
    95003700 => Some(99044075),
    95003800 => Some(99044076),
    95003900 => Some(99044077),
    95004000 => Some(99044078),
    95004200 => Some(99044079),
    95004300 => Some(99044080),
    95004400 => Some(99044081),
    95004500 => Some(99044082),
    95004600 => Some(99044083),
    99045000 => Some(99044000),
    99045001 => Some(99044001),
    99045002 => Some(99044007),
    99045003 => Some(99044021),
    99045004 => Some(99044048),
    99045200 => Some(99044063),
    99045201 => Some(99044064),
    99045210 => Some(99044065),
    99045211 => Some(99044067),
    99045212 => Some(99044066),
    99045700 => Some(99044046),
    _ => None,
 }
}
pub unsafe fn retire(player:usize,base:usize,owner:i32)->bool{
 if player==0||base==0||crate::read_ptr(player+0x190)==0{return false;}
 let mut ids=vec![owner];if let Some(id)=carrier(owner){ids.push(id);}
 if let Some(rank)=JUMP.iter().position(|v|*v==owner){ids.extend((0..3).map(|n|99045300+rank as i32*10+n));}
 if let Some(rank)=PARRY.iter().position(|v|*v==owner){ids.push(99045320+rank as i32);}
 if [8818600,8818700,8818800,8847900,8848000].contains(&owner){ids.push(owner+1);}
 for id in &ids{lease(player,base,*id,false);}
 ids.into_iter().all(|id|!crate::has_effect(player,id,base))
}
pub fn controller(id:i32)->Option<i32>{if JUMP.contains(&id){Some(95002300)}else if PARRY.contains(&id){Some(95002400)}else{None}}
pub fn jump_bonuses(layer:usize)->[i32;2]{if (1..=3).contains(&layer){[99045300+layer as i32-1,99045310+layer as i32-1]}else{[0;2]}}
unsafe fn lease(player:usize,base:usize,id:i32,wanted:bool){
 let present=crate::has_effect(player,id,base);
 if wanted&&!present{let f:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);f(player,id,0);}
 else if !wanted&&present{let f:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);f(crate::read_ptr(player+0x190),id);}
}
pub unsafe fn jump(player:usize,base:usize,buff:Option<i32>){
 let layer=buff.and_then(|b|crate::slingshot::BUFFS.iter().position(|v|*v==b)).map_or(0,|i|i+1);
 let selected=jump_bonuses(layer);
 let top=highest(&JUMP.map(|id|crate::has_effect(player,id,base)));
 for rank in 0..JUMP.len(){for n in 0..3{let id=99045300+rank as i32*10+n;lease(player,base,id,id==selected[rank]&&top==Some(rank));}}
}
pub unsafe fn parry(player:usize,base:usize){
 if player==0||base==0||crate::read_ptr(player+0x190)==0{return;}
 let active=crate::has_effect(player,crate::parry::COUNTER,base)&&crate::has_effect(player,crate::parry::OWNER,base);
 parry_state(player,base,active);
}
pub unsafe fn parry_state(player:usize,base:usize,active:bool){
 let held=PARRY.iter().any(|id|crate::has_effect(player,*id,base));
 let stats=if active&&held{crate::native_actor::stats(player)}else{0};
 let active=active&&stats!=0&&!crate::native_actor::incapacitated(player,stats);
 let top=highest(&PARRY.map(|id|crate::has_effect(player,id,base)));
 for i in 0..PARRY.len(){lease(player,base,99045320+i as i32,active&&top==Some(i));}
}
#[cfg(test)]mod tests{use super::*;#[test]fn independent_identity_shared_controller_and_three_layers(){
 assert_eq!(JUMP.map(controller),[Some(95002300);2]);assert_eq!(PARRY.map(controller),[Some(95002400);3]);
 for n in 1..=3{assert_eq!(jump_bonuses(n),[99045300+n as i32-1,99045310+n as i32-1]);}assert_eq!(jump_bonuses(0),[0;2]);assert_eq!(jump_bonuses(4),[0;2]);
}}
