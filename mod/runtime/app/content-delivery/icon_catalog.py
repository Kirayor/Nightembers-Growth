"""Category icons borrowed from confirmed vanilla rows, not new artwork."""

def positive_icon(family):
    family=str(family)
    if family.isdecimal():family=str(int(family))
    if family=='31':return {'id':20006,'sourceEffect':8660000}
    if family=='32':return {'id':20008,'sourceEffect':8660100}
    if family=='0':return {'id':20291,'sourceAttachment':310000}
    if family=='1':return {'id':20292,'sourceAttachment':310100}
    if family=='2':return {'id':20293,'sourceAttachment':310200}
    if family in ('12','24'):return {'id':20208,'sourceAttachment':340000 if family=='12' else 340500}
    if family.isdecimal() and 13<=int(family)<=22:return {'id':20206,'sourceAttachment':6641000}
    return {'id':20206,'sourceAttachment':312501 if family=='prosthesis' else 320000}

# A source shows an existing category icon, not identical mechanics or provenance.
ORDINARY={
 'hp':(20260,8760000),'fp':(20258,8760100),'stamina':(20259,8760200),
 'physical_taken':(20269,8761000),'element_taken':(20269,8761100),
 'element_attack':(20068,8810000),'fp_cost':(20258,8760100),
 'runes':(20302,6840000),'resistance':(20269,8762000),'attribute_pair':(20268,6830000)}
SPECIAL={
 'flask_fp':(20258,8760100),'flask_pair':(20269,8762000),
 'rune_burden':(20068,8810000),'grace_burden':(20068,8810000),
 'rune_proc':(20302,6840000),'critical':(22206,8642000),
 'combo_fatigue':(20259,8760200),'poison_rot':(20269,8762000),
 'bleed_frost':(20269,8762000),'sleep_madness':(20269,8762000),
 'team_rescue':(20260,8760000)}

def category_icon(group,key):
    icon,source=({'ordinary':ORDINARY,'special':SPECIAL}[group])[key]
    return {'id':icon,'sourceAttachment':source,'provenance':'category reference; effect semantics may differ'}
