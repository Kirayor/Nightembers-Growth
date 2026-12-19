// Included inside the original noisy module: observe its authoritative state.
impl Lava {
 pub fn observation(&self,player:usize,stats:usize)->Option<[u32;3]>{
  if self.player!=player||self.stats!=stats{return None;}
  let flags=self.owned as u32|((self.live as u32)<<1)|((self.open as u32)<<2)|((self.pending as u32)<<3);
  Some([if self.live{self.stacks as u32}else{0},flags,self.factor(player).to_bits()])
 }
}
#[cfg(test)]mod observation_tests{use super::*;
 #[test]fn snapshot_follows_charge_cap_release_cleanup_and_identity(){
  let mut l=Lava::default();l.synchronize(1,2,true);
  assert_eq!(l.observation(1,2).unwrap(),[0,1,1f32.to_bits()]);assert!(l.observation(3,4).is_none());
  l.mark(true);l.tick(0.,true);l.created(1,10,BULLET_BASE+2);
  for _ in 0..15{l.mark(true);}
  let v=l.observation(1,2).unwrap();assert_eq!(v[0],10);assert_eq!(v[1]&6,6);assert_eq!(f32::from_bits(v[2]),2.5);
  l.created(1,11,BULLET_BASE+4);assert_eq!(l.observation(1,2).unwrap()[1]&4,0);
  l.removed(10);l.removed(11);l.tick(0.016,true);l.tick(0.016,true);
  assert_eq!(l.observation(1,2).unwrap()[0],0);assert_eq!(l.observation(1,2).unwrap()[2],1f32.to_bits());
  l.synchronize(1,2,false);assert_eq!(l.observation(1,2).unwrap()[1],0);
 }
}
