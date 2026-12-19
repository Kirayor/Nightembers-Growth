/* Missing fields are not proof. The caller must already have a verified
 * source for this exact actor, creation epoch and generation-bearing handle. */
static int transfer_compatible(const nr_marker_item *old,const nr_marker_item *now) {
    return old->handle==now->handle &&
        (!now->creation_id || old->creation_id==now->creation_id) &&
        (!now->native_version || old->native_version==now->native_version) &&
        (!now->domain_key || old->domain_key==now->domain_key) &&
        (!now->domain_revision || old->domain_revision==now->domain_revision) &&
        (!now->domain_uuid[0] || !memcmp(old->domain_uuid,now->domain_uuid,sizeof(old->domain_uuid))) &&
        (!now->definition || (old->definition==now->definition && old->custom_id==now->custom_id &&
                              !memcmp(old->attachments,now->attachments,sizeof(old->attachments))));
}
