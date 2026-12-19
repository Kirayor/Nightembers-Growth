/* Startup-only validation of the packaged profile and the observed game image. */
static int backlash_bad(char *detail, size_t capacity, const char *field,
                        int row, unsigned offset, unsigned expected, unsigned actual) {
    sprintf_s(detail, capacity,
              "field=%s row=%d offset=0x%x expected=0x%x actual=0x%x",
              field, row, offset, expected, actual);
    return 0;
}

static int backlash_validate(void *module, const nr_backlash_profile *p, int already_enabled,
                             char *detail, size_t capacity) {
    static const unsigned rate_offsets[] = {56,60,64,68,476};
    static const unsigned condition[] = {380,379,2280,2378,2379};
    unsigned i, j;
    if(already_enabled || !module || !p)
        return backlash_bad(detail,capacity,already_enabled?"already_enabled":(!module?"module_present":"profile_present"),
                            -1,0,already_enabled?0:1,already_enabled?1:0);
#define HEADER(field, expected) if(p->field!=(expected)) return backlash_bad(detail,capacity,#field,-1,offsetof(nr_backlash_profile,field),expected,p->field)
    HEADER(magic,0x4e52424b); HEADER(abi,1); HEADER(image_size,0x7c5d600);
    HEADER(pe_timestamp,0x69e0dc2a); HEADER(source,16); HEADER(reserved,0);
    HEADER(listener_base,9600196); HEADER(marker_base,9600201);
#undef HEADER
    for(i=0;i<10;i++) {
        const unsigned char *row=p->rows[i];
#define CHECK(read, offset, expected, field) do { unsigned actual=read(row+(offset)); unsigned want=(expected); \
        if(actual!=want)return backlash_bad(detail,capacity,field,(int)i,offset,want,actual); } while(0)
        for(j=0;j<sizeof(rate_offsets)/sizeof(rate_offsets[0]);j++)
            CHECK(word,rate_offsets[j],0x3f800000,"rate_f32_bits");
        CHECK(half,0x156,0,"state");
        CHECK(word,0x124,UINT32_MAX,"effect_124");
        CHECK(word,0x12c,UINT32_MAX,"effect_12c");
        CHECK(word,8,i<5?0xbf800000u:0x41a00000u,"lifetime_f32_bits");
        CHECK(half,0x2b8,i<5?condition[i]:0,"condition_1");
        CHECK(half,0x2ba,i==0?2064:0,"condition_2");
        CHECK(half,0x2bc,0,"condition_3");
        CHECK(word,0x128,i<5?p->marker_base+i:UINT32_MAX,"marker");
        CHECK(half,0x13e,i==2?0:20,"category");
#undef CHECK
    }
    for(i=0;i<sizeof(backlash_route_anchors)/sizeof(backlash_route_anchors[0]);i++) {
        unsigned rva=backlash_route_anchors[i].rva, size=backlash_route_anchors[i].size;
        const unsigned char *expected=backlash_route_anchors[i].bytes;
        unsigned char actual[64];
        if(nr_source_matches(module,rva,expected,size))continue;
        if(!copy(actual,(uint64_t)(uintptr_t)module+rva,size)){
            sprintf_s(detail,capacity,"field=anchor index=%u rva=0x%x length=%u actual=unreadable",i,rva,size);
            return 0;
        }
        for(j=0;j<size && actual[j]==expected[j];j++){}
        if(j<size)sprintf_s(detail,capacity,"field=anchor index=%u rva=0x%x byte=%u expected=0x%02x actual=0x%02x",i,rva,j,expected[j],actual[j]);
        else sprintf_s(detail,capacity,"field=anchor index=%u rva=0x%x actual=changed_between_reads",i,rva);
        return 0;
    }
    return 1;
}
