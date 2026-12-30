// Every row of std.asm.a64's vector and floating-point table: arrangements, registers 0 to 31,
// scalar and vector forms, elements, lists, immediates. Generated, then kept only what gas assembles.
    .text
    add v0.8b, v7.8b, v19.8b
    add v31.8b, v19.8b, v7.8b
    add v0.16b, v7.16b, v19.16b
    add v31.16b, v19.16b, v7.16b
    add v0.4h, v7.4h, v19.4h
    add v31.4h, v19.4h, v7.4h
    add v0.8h, v7.8h, v19.8h
    add v31.8h, v19.8h, v7.8h
    add v0.2s, v7.2s, v19.2s
    add v31.2s, v19.2s, v7.2s
    add v0.4s, v7.4s, v19.4s
    add v31.4s, v19.4s, v7.4s
    add v0.2d, v7.2d, v19.2d
    add v31.2d, v19.2d, v7.2d
    sub v0.8b, v7.8b, v19.8b
    sub v31.8b, v19.8b, v7.8b
    sub v0.16b, v7.16b, v19.16b
    sub v31.16b, v19.16b, v7.16b
    sub v0.4h, v7.4h, v19.4h
    sub v31.4h, v19.4h, v7.4h
    sub v0.8h, v7.8h, v19.8h
    sub v31.8h, v19.8h, v7.8h
    sub v0.2s, v7.2s, v19.2s
    sub v31.2s, v19.2s, v7.2s
    sub v0.4s, v7.4s, v19.4s
    sub v31.4s, v19.4s, v7.4s
    sub v0.2d, v7.2d, v19.2d
    sub v31.2d, v19.2d, v7.2d
    mul v0.8b, v7.8b, v19.8b
    mul v31.8b, v19.8b, v7.8b
    mul v0.16b, v7.16b, v19.16b
    mul v31.16b, v19.16b, v7.16b
    mul v0.4h, v7.4h, v19.4h
    mul v31.4h, v19.4h, v7.4h
    mul v0.8h, v7.8h, v19.8h
    mul v31.8h, v19.8h, v7.8h
    mul v0.2s, v7.2s, v19.2s
    mul v31.2s, v19.2s, v7.2s
    mul v0.4s, v7.4s, v19.4s
    mul v31.4s, v19.4s, v7.4s
    mla v0.8b, v7.8b, v19.8b
    mla v31.8b, v19.8b, v7.8b
    mla v0.16b, v7.16b, v19.16b
    mla v31.16b, v19.16b, v7.16b
    mla v0.4h, v7.4h, v19.4h
    mla v31.4h, v19.4h, v7.4h
    mla v0.8h, v7.8h, v19.8h
    mla v31.8h, v19.8h, v7.8h
    mla v0.2s, v7.2s, v19.2s
    mla v31.2s, v19.2s, v7.2s
    mla v0.4s, v7.4s, v19.4s
    mla v31.4s, v19.4s, v7.4s
    mls v0.8b, v7.8b, v19.8b
    mls v31.8b, v19.8b, v7.8b
    mls v0.16b, v7.16b, v19.16b
    mls v31.16b, v19.16b, v7.16b
    mls v0.4h, v7.4h, v19.4h
    mls v31.4h, v19.4h, v7.4h
    mls v0.8h, v7.8h, v19.8h
    mls v31.8h, v19.8h, v7.8h
    mls v0.2s, v7.2s, v19.2s
    mls v31.2s, v19.2s, v7.2s
    mls v0.4s, v7.4s, v19.4s
    mls v31.4s, v19.4s, v7.4s
    cmeq v0.8b, v7.8b, v19.8b
    cmeq v31.8b, v19.8b, v7.8b
    cmeq v0.16b, v7.16b, v19.16b
    cmeq v31.16b, v19.16b, v7.16b
    cmeq v0.4h, v7.4h, v19.4h
    cmeq v31.4h, v19.4h, v7.4h
    cmeq v0.8h, v7.8h, v19.8h
    cmeq v31.8h, v19.8h, v7.8h
    cmeq v0.2s, v7.2s, v19.2s
    cmeq v31.2s, v19.2s, v7.2s
    cmeq v0.4s, v7.4s, v19.4s
    cmeq v31.4s, v19.4s, v7.4s
    cmeq v0.2d, v7.2d, v19.2d
    cmeq v31.2d, v19.2d, v7.2d
    cmeq v0.8b, v7.8b, #0
    cmeq v0.16b, v7.16b, #0
    cmeq v0.4h, v7.4h, #0
    cmeq v0.8h, v7.8h, #0
    cmeq v0.2s, v7.2s, #0
    cmeq v0.4s, v7.4s, #0
    cmeq v0.2d, v7.2d, #0
    cmtst v0.8b, v7.8b, v19.8b
    cmtst v31.8b, v19.8b, v7.8b
    cmtst v0.16b, v7.16b, v19.16b
    cmtst v31.16b, v19.16b, v7.16b
    cmtst v0.4h, v7.4h, v19.4h
    cmtst v31.4h, v19.4h, v7.4h
    cmtst v0.8h, v7.8h, v19.8h
    cmtst v31.8h, v19.8h, v7.8h
    cmtst v0.2s, v7.2s, v19.2s
    cmtst v31.2s, v19.2s, v7.2s
    cmtst v0.4s, v7.4s, v19.4s
    cmtst v31.4s, v19.4s, v7.4s
    cmtst v0.2d, v7.2d, v19.2d
    cmtst v31.2d, v19.2d, v7.2d
    cmgt v0.8b, v7.8b, v19.8b
    cmgt v31.8b, v19.8b, v7.8b
    cmgt v0.16b, v7.16b, v19.16b
    cmgt v31.16b, v19.16b, v7.16b
    cmgt v0.4h, v7.4h, v19.4h
    cmgt v31.4h, v19.4h, v7.4h
    cmgt v0.8h, v7.8h, v19.8h
    cmgt v31.8h, v19.8h, v7.8h
    cmgt v0.2s, v7.2s, v19.2s
    cmgt v31.2s, v19.2s, v7.2s
    cmgt v0.4s, v7.4s, v19.4s
    cmgt v31.4s, v19.4s, v7.4s
    cmgt v0.2d, v7.2d, v19.2d
    cmgt v31.2d, v19.2d, v7.2d
    cmgt v0.8b, v7.8b, #0
    cmgt v0.16b, v7.16b, #0
    cmgt v0.4h, v7.4h, #0
    cmgt v0.8h, v7.8h, #0
    cmgt v0.2s, v7.2s, #0
    cmgt v0.4s, v7.4s, #0
    cmgt v0.2d, v7.2d, #0
    cmge v0.8b, v7.8b, v19.8b
    cmge v31.8b, v19.8b, v7.8b
    cmge v0.16b, v7.16b, v19.16b
    cmge v31.16b, v19.16b, v7.16b
    cmge v0.4h, v7.4h, v19.4h
    cmge v31.4h, v19.4h, v7.4h
    cmge v0.8h, v7.8h, v19.8h
    cmge v31.8h, v19.8h, v7.8h
    cmge v0.2s, v7.2s, v19.2s
    cmge v31.2s, v19.2s, v7.2s
    cmge v0.4s, v7.4s, v19.4s
    cmge v31.4s, v19.4s, v7.4s
    cmge v0.2d, v7.2d, v19.2d
    cmge v31.2d, v19.2d, v7.2d
    cmge v0.8b, v7.8b, #0
    cmge v0.16b, v7.16b, #0
    cmge v0.4h, v7.4h, #0
    cmge v0.8h, v7.8h, #0
    cmge v0.2s, v7.2s, #0
    cmge v0.4s, v7.4s, #0
    cmge v0.2d, v7.2d, #0
    cmhi v0.8b, v7.8b, v19.8b
    cmhi v31.8b, v19.8b, v7.8b
    cmhi v0.16b, v7.16b, v19.16b
    cmhi v31.16b, v19.16b, v7.16b
    cmhi v0.4h, v7.4h, v19.4h
    cmhi v31.4h, v19.4h, v7.4h
    cmhi v0.8h, v7.8h, v19.8h
    cmhi v31.8h, v19.8h, v7.8h
    cmhi v0.2s, v7.2s, v19.2s
    cmhi v31.2s, v19.2s, v7.2s
    cmhi v0.4s, v7.4s, v19.4s
    cmhi v31.4s, v19.4s, v7.4s
    cmhi v0.2d, v7.2d, v19.2d
    cmhi v31.2d, v19.2d, v7.2d
    cmhs v0.8b, v7.8b, v19.8b
    cmhs v31.8b, v19.8b, v7.8b
    cmhs v0.16b, v7.16b, v19.16b
    cmhs v31.16b, v19.16b, v7.16b
    cmhs v0.4h, v7.4h, v19.4h
    cmhs v31.4h, v19.4h, v7.4h
    cmhs v0.8h, v7.8h, v19.8h
    cmhs v31.8h, v19.8h, v7.8h
    cmhs v0.2s, v7.2s, v19.2s
    cmhs v31.2s, v19.2s, v7.2s
    cmhs v0.4s, v7.4s, v19.4s
    cmhs v31.4s, v19.4s, v7.4s
    cmhs v0.2d, v7.2d, v19.2d
    cmhs v31.2d, v19.2d, v7.2d
    smax v0.8b, v7.8b, v19.8b
    smax v31.8b, v19.8b, v7.8b
    smax v0.16b, v7.16b, v19.16b
    smax v31.16b, v19.16b, v7.16b
    smax v0.4h, v7.4h, v19.4h
    smax v31.4h, v19.4h, v7.4h
    smax v0.8h, v7.8h, v19.8h
    smax v31.8h, v19.8h, v7.8h
    smax v0.2s, v7.2s, v19.2s
    smax v31.2s, v19.2s, v7.2s
    smax v0.4s, v7.4s, v19.4s
    smax v31.4s, v19.4s, v7.4s
    smin v0.8b, v7.8b, v19.8b
    smin v31.8b, v19.8b, v7.8b
    smin v0.16b, v7.16b, v19.16b
    smin v31.16b, v19.16b, v7.16b
    smin v0.4h, v7.4h, v19.4h
    smin v31.4h, v19.4h, v7.4h
    smin v0.8h, v7.8h, v19.8h
    smin v31.8h, v19.8h, v7.8h
    smin v0.2s, v7.2s, v19.2s
    smin v31.2s, v19.2s, v7.2s
    smin v0.4s, v7.4s, v19.4s
    smin v31.4s, v19.4s, v7.4s
    umax v0.8b, v7.8b, v19.8b
    umax v31.8b, v19.8b, v7.8b
    umax v0.16b, v7.16b, v19.16b
    umax v31.16b, v19.16b, v7.16b
    umax v0.4h, v7.4h, v19.4h
    umax v31.4h, v19.4h, v7.4h
    umax v0.8h, v7.8h, v19.8h
    umax v31.8h, v19.8h, v7.8h
    umax v0.2s, v7.2s, v19.2s
    umax v31.2s, v19.2s, v7.2s
    umax v0.4s, v7.4s, v19.4s
    umax v31.4s, v19.4s, v7.4s
    umin v0.8b, v7.8b, v19.8b
    umin v31.8b, v19.8b, v7.8b
    umin v0.16b, v7.16b, v19.16b
    umin v31.16b, v19.16b, v7.16b
    umin v0.4h, v7.4h, v19.4h
    umin v31.4h, v19.4h, v7.4h
    umin v0.8h, v7.8h, v19.8h
    umin v31.8h, v19.8h, v7.8h
    umin v0.2s, v7.2s, v19.2s
    umin v31.2s, v19.2s, v7.2s
    umin v0.4s, v7.4s, v19.4s
    umin v31.4s, v19.4s, v7.4s
    addp v0.8b, v7.8b, v19.8b
    addp v31.8b, v19.8b, v7.8b
    addp v0.16b, v7.16b, v19.16b
    addp v31.16b, v19.16b, v7.16b
    addp v0.4h, v7.4h, v19.4h
    addp v31.4h, v19.4h, v7.4h
    addp v0.8h, v7.8h, v19.8h
    addp v31.8h, v19.8h, v7.8h
    addp v0.2s, v7.2s, v19.2s
    addp v31.2s, v19.2s, v7.2s
    addp v0.4s, v7.4s, v19.4s
    addp v31.4s, v19.4s, v7.4s
    addp v0.2d, v7.2d, v19.2d
    addp v31.2d, v19.2d, v7.2d
    addp d0, v1.2d
    addp d31, v7.2d
    smaxp v0.8b, v7.8b, v19.8b
    smaxp v31.8b, v19.8b, v7.8b
    smaxp v0.16b, v7.16b, v19.16b
    smaxp v31.16b, v19.16b, v7.16b
    smaxp v0.4h, v7.4h, v19.4h
    smaxp v31.4h, v19.4h, v7.4h
    smaxp v0.8h, v7.8h, v19.8h
    smaxp v31.8h, v19.8h, v7.8h
    smaxp v0.2s, v7.2s, v19.2s
    smaxp v31.2s, v19.2s, v7.2s
    smaxp v0.4s, v7.4s, v19.4s
    smaxp v31.4s, v19.4s, v7.4s
    sminp v0.8b, v7.8b, v19.8b
    sminp v31.8b, v19.8b, v7.8b
    sminp v0.16b, v7.16b, v19.16b
    sminp v31.16b, v19.16b, v7.16b
    sminp v0.4h, v7.4h, v19.4h
    sminp v31.4h, v19.4h, v7.4h
    sminp v0.8h, v7.8h, v19.8h
    sminp v31.8h, v19.8h, v7.8h
    sminp v0.2s, v7.2s, v19.2s
    sminp v31.2s, v19.2s, v7.2s
    sminp v0.4s, v7.4s, v19.4s
    sminp v31.4s, v19.4s, v7.4s
    umaxp v0.8b, v7.8b, v19.8b
    umaxp v31.8b, v19.8b, v7.8b
    umaxp v0.16b, v7.16b, v19.16b
    umaxp v31.16b, v19.16b, v7.16b
    umaxp v0.4h, v7.4h, v19.4h
    umaxp v31.4h, v19.4h, v7.4h
    umaxp v0.8h, v7.8h, v19.8h
    umaxp v31.8h, v19.8h, v7.8h
    umaxp v0.2s, v7.2s, v19.2s
    umaxp v31.2s, v19.2s, v7.2s
    umaxp v0.4s, v7.4s, v19.4s
    umaxp v31.4s, v19.4s, v7.4s
    uminp v0.8b, v7.8b, v19.8b
    uminp v31.8b, v19.8b, v7.8b
    uminp v0.16b, v7.16b, v19.16b
    uminp v31.16b, v19.16b, v7.16b
    uminp v0.4h, v7.4h, v19.4h
    uminp v31.4h, v19.4h, v7.4h
    uminp v0.8h, v7.8h, v19.8h
    uminp v31.8h, v19.8h, v7.8h
    uminp v0.2s, v7.2s, v19.2s
    uminp v31.2s, v19.2s, v7.2s
    uminp v0.4s, v7.4s, v19.4s
    uminp v31.4s, v19.4s, v7.4s
    sshl v0.8b, v7.8b, v19.8b
    sshl v31.8b, v19.8b, v7.8b
    sshl v0.16b, v7.16b, v19.16b
    sshl v31.16b, v19.16b, v7.16b
    sshl v0.4h, v7.4h, v19.4h
    sshl v31.4h, v19.4h, v7.4h
    sshl v0.8h, v7.8h, v19.8h
    sshl v31.8h, v19.8h, v7.8h
    sshl v0.2s, v7.2s, v19.2s
    sshl v31.2s, v19.2s, v7.2s
    sshl v0.4s, v7.4s, v19.4s
    sshl v31.4s, v19.4s, v7.4s
    sshl v0.2d, v7.2d, v19.2d
    sshl v31.2d, v19.2d, v7.2d
    ushl v0.8b, v7.8b, v19.8b
    ushl v31.8b, v19.8b, v7.8b
    ushl v0.16b, v7.16b, v19.16b
    ushl v31.16b, v19.16b, v7.16b
    ushl v0.4h, v7.4h, v19.4h
    ushl v31.4h, v19.4h, v7.4h
    ushl v0.8h, v7.8h, v19.8h
    ushl v31.8h, v19.8h, v7.8h
    ushl v0.2s, v7.2s, v19.2s
    ushl v31.2s, v19.2s, v7.2s
    ushl v0.4s, v7.4s, v19.4s
    ushl v31.4s, v19.4s, v7.4s
    ushl v0.2d, v7.2d, v19.2d
    ushl v31.2d, v19.2d, v7.2d
    sqadd v0.8b, v7.8b, v19.8b
    sqadd v31.8b, v19.8b, v7.8b
    sqadd v0.16b, v7.16b, v19.16b
    sqadd v31.16b, v19.16b, v7.16b
    sqadd v0.4h, v7.4h, v19.4h
    sqadd v31.4h, v19.4h, v7.4h
    sqadd v0.8h, v7.8h, v19.8h
    sqadd v31.8h, v19.8h, v7.8h
    sqadd v0.2s, v7.2s, v19.2s
    sqadd v31.2s, v19.2s, v7.2s
    sqadd v0.4s, v7.4s, v19.4s
    sqadd v31.4s, v19.4s, v7.4s
    sqadd v0.2d, v7.2d, v19.2d
    sqadd v31.2d, v19.2d, v7.2d
    uqadd v0.8b, v7.8b, v19.8b
    uqadd v31.8b, v19.8b, v7.8b
    uqadd v0.16b, v7.16b, v19.16b
    uqadd v31.16b, v19.16b, v7.16b
    uqadd v0.4h, v7.4h, v19.4h
    uqadd v31.4h, v19.4h, v7.4h
    uqadd v0.8h, v7.8h, v19.8h
    uqadd v31.8h, v19.8h, v7.8h
    uqadd v0.2s, v7.2s, v19.2s
    uqadd v31.2s, v19.2s, v7.2s
    uqadd v0.4s, v7.4s, v19.4s
    uqadd v31.4s, v19.4s, v7.4s
    uqadd v0.2d, v7.2d, v19.2d
    uqadd v31.2d, v19.2d, v7.2d
    sqsub v0.8b, v7.8b, v19.8b
    sqsub v31.8b, v19.8b, v7.8b
    sqsub v0.16b, v7.16b, v19.16b
    sqsub v31.16b, v19.16b, v7.16b
    sqsub v0.4h, v7.4h, v19.4h
    sqsub v31.4h, v19.4h, v7.4h
    sqsub v0.8h, v7.8h, v19.8h
    sqsub v31.8h, v19.8h, v7.8h
    sqsub v0.2s, v7.2s, v19.2s
    sqsub v31.2s, v19.2s, v7.2s
    sqsub v0.4s, v7.4s, v19.4s
    sqsub v31.4s, v19.4s, v7.4s
    sqsub v0.2d, v7.2d, v19.2d
    sqsub v31.2d, v19.2d, v7.2d
    uqsub v0.8b, v7.8b, v19.8b
    uqsub v31.8b, v19.8b, v7.8b
    uqsub v0.16b, v7.16b, v19.16b
    uqsub v31.16b, v19.16b, v7.16b
    uqsub v0.4h, v7.4h, v19.4h
    uqsub v31.4h, v19.4h, v7.4h
    uqsub v0.8h, v7.8h, v19.8h
    uqsub v31.8h, v19.8h, v7.8h
    uqsub v0.2s, v7.2s, v19.2s
    uqsub v31.2s, v19.2s, v7.2s
    uqsub v0.4s, v7.4s, v19.4s
    uqsub v31.4s, v19.4s, v7.4s
    uqsub v0.2d, v7.2d, v19.2d
    uqsub v31.2d, v19.2d, v7.2d
    urhadd v0.8b, v7.8b, v19.8b
    urhadd v31.8b, v19.8b, v7.8b
    urhadd v0.16b, v7.16b, v19.16b
    urhadd v31.16b, v19.16b, v7.16b
    urhadd v0.4h, v7.4h, v19.4h
    urhadd v31.4h, v19.4h, v7.4h
    urhadd v0.8h, v7.8h, v19.8h
    urhadd v31.8h, v19.8h, v7.8h
    urhadd v0.2s, v7.2s, v19.2s
    urhadd v31.2s, v19.2s, v7.2s
    urhadd v0.4s, v7.4s, v19.4s
    urhadd v31.4s, v19.4s, v7.4s
    uabd v0.8b, v7.8b, v19.8b
    uabd v31.8b, v19.8b, v7.8b
    uabd v0.16b, v7.16b, v19.16b
    uabd v31.16b, v19.16b, v7.16b
    uabd v0.4h, v7.4h, v19.4h
    uabd v31.4h, v19.4h, v7.4h
    uabd v0.8h, v7.8h, v19.8h
    uabd v31.8h, v19.8h, v7.8h
    uabd v0.2s, v7.2s, v19.2s
    uabd v31.2s, v19.2s, v7.2s
    uabd v0.4s, v7.4s, v19.4s
    uabd v31.4s, v19.4s, v7.4s
    sabd v0.8b, v7.8b, v19.8b
    sabd v31.8b, v19.8b, v7.8b
    sabd v0.16b, v7.16b, v19.16b
    sabd v31.16b, v19.16b, v7.16b
    sabd v0.4h, v7.4h, v19.4h
    sabd v31.4h, v19.4h, v7.4h
    sabd v0.8h, v7.8h, v19.8h
    sabd v31.8h, v19.8h, v7.8h
    sabd v0.2s, v7.2s, v19.2s
    sabd v31.2s, v19.2s, v7.2s
    sabd v0.4s, v7.4s, v19.4s
    sabd v31.4s, v19.4s, v7.4s
    zip1 v0.8b, v7.8b, v19.8b
    zip1 v31.8b, v19.8b, v7.8b
    zip1 v0.16b, v7.16b, v19.16b
    zip1 v31.16b, v19.16b, v7.16b
    zip1 v0.4h, v7.4h, v19.4h
    zip1 v31.4h, v19.4h, v7.4h
    zip1 v0.8h, v7.8h, v19.8h
    zip1 v31.8h, v19.8h, v7.8h
    zip1 v0.2s, v7.2s, v19.2s
    zip1 v31.2s, v19.2s, v7.2s
    zip1 v0.4s, v7.4s, v19.4s
    zip1 v31.4s, v19.4s, v7.4s
    zip1 v0.2d, v7.2d, v19.2d
    zip1 v31.2d, v19.2d, v7.2d
    zip2 v0.8b, v7.8b, v19.8b
    zip2 v31.8b, v19.8b, v7.8b
    zip2 v0.16b, v7.16b, v19.16b
    zip2 v31.16b, v19.16b, v7.16b
    zip2 v0.4h, v7.4h, v19.4h
    zip2 v31.4h, v19.4h, v7.4h
    zip2 v0.8h, v7.8h, v19.8h
    zip2 v31.8h, v19.8h, v7.8h
    zip2 v0.2s, v7.2s, v19.2s
    zip2 v31.2s, v19.2s, v7.2s
    zip2 v0.4s, v7.4s, v19.4s
    zip2 v31.4s, v19.4s, v7.4s
    zip2 v0.2d, v7.2d, v19.2d
    zip2 v31.2d, v19.2d, v7.2d
    uzp1 v0.8b, v7.8b, v19.8b
    uzp1 v31.8b, v19.8b, v7.8b
    uzp1 v0.16b, v7.16b, v19.16b
    uzp1 v31.16b, v19.16b, v7.16b
    uzp1 v0.4h, v7.4h, v19.4h
    uzp1 v31.4h, v19.4h, v7.4h
    uzp1 v0.8h, v7.8h, v19.8h
    uzp1 v31.8h, v19.8h, v7.8h
    uzp1 v0.2s, v7.2s, v19.2s
    uzp1 v31.2s, v19.2s, v7.2s
    uzp1 v0.4s, v7.4s, v19.4s
    uzp1 v31.4s, v19.4s, v7.4s
    uzp1 v0.2d, v7.2d, v19.2d
    uzp1 v31.2d, v19.2d, v7.2d
    uzp2 v0.8b, v7.8b, v19.8b
    uzp2 v31.8b, v19.8b, v7.8b
    uzp2 v0.16b, v7.16b, v19.16b
    uzp2 v31.16b, v19.16b, v7.16b
    uzp2 v0.4h, v7.4h, v19.4h
    uzp2 v31.4h, v19.4h, v7.4h
    uzp2 v0.8h, v7.8h, v19.8h
    uzp2 v31.8h, v19.8h, v7.8h
    uzp2 v0.2s, v7.2s, v19.2s
    uzp2 v31.2s, v19.2s, v7.2s
    uzp2 v0.4s, v7.4s, v19.4s
    uzp2 v31.4s, v19.4s, v7.4s
    uzp2 v0.2d, v7.2d, v19.2d
    uzp2 v31.2d, v19.2d, v7.2d
    trn1 v0.8b, v7.8b, v19.8b
    trn1 v31.8b, v19.8b, v7.8b
    trn1 v0.16b, v7.16b, v19.16b
    trn1 v31.16b, v19.16b, v7.16b
    trn1 v0.4h, v7.4h, v19.4h
    trn1 v31.4h, v19.4h, v7.4h
    trn1 v0.8h, v7.8h, v19.8h
    trn1 v31.8h, v19.8h, v7.8h
    trn1 v0.2s, v7.2s, v19.2s
    trn1 v31.2s, v19.2s, v7.2s
    trn1 v0.4s, v7.4s, v19.4s
    trn1 v31.4s, v19.4s, v7.4s
    trn1 v0.2d, v7.2d, v19.2d
    trn1 v31.2d, v19.2d, v7.2d
    trn2 v0.8b, v7.8b, v19.8b
    trn2 v31.8b, v19.8b, v7.8b
    trn2 v0.16b, v7.16b, v19.16b
    trn2 v31.16b, v19.16b, v7.16b
    trn2 v0.4h, v7.4h, v19.4h
    trn2 v31.4h, v19.4h, v7.4h
    trn2 v0.8h, v7.8h, v19.8h
    trn2 v31.8h, v19.8h, v7.8h
    trn2 v0.2s, v7.2s, v19.2s
    trn2 v31.2s, v19.2s, v7.2s
    trn2 v0.4s, v7.4s, v19.4s
    trn2 v31.4s, v19.4s, v7.4s
    trn2 v0.2d, v7.2d, v19.2d
    trn2 v31.2d, v19.2d, v7.2d
    and v0.8b, v7.8b, v19.8b
    and v31.8b, v19.8b, v7.8b
    and v0.16b, v7.16b, v19.16b
    and v31.16b, v19.16b, v7.16b
    bic v0.8b, v7.8b, v19.8b
    bic v31.8b, v19.8b, v7.8b
    bic v0.16b, v7.16b, v19.16b
    bic v31.16b, v19.16b, v7.16b
    orr v0.8b, v7.8b, v19.8b
    orr v31.8b, v19.8b, v7.8b
    orr v0.16b, v7.16b, v19.16b
    orr v31.16b, v19.16b, v7.16b
    orn v0.8b, v7.8b, v19.8b
    orn v31.8b, v19.8b, v7.8b
    orn v0.16b, v7.16b, v19.16b
    orn v31.16b, v19.16b, v7.16b
    eor v0.8b, v7.8b, v19.8b
    eor v31.8b, v19.8b, v7.8b
    eor v0.16b, v7.16b, v19.16b
    eor v31.16b, v19.16b, v7.16b
    bsl v0.8b, v7.8b, v19.8b
    bsl v31.8b, v19.8b, v7.8b
    bsl v0.16b, v7.16b, v19.16b
    bsl v31.16b, v19.16b, v7.16b
    bit v0.8b, v7.8b, v19.8b
    bit v31.8b, v19.8b, v7.8b
    bit v0.16b, v7.16b, v19.16b
    bit v31.16b, v19.16b, v7.16b
    bif v0.8b, v7.8b, v19.8b
    bif v31.8b, v19.8b, v7.8b
    bif v0.16b, v7.16b, v19.16b
    bif v31.16b, v19.16b, v7.16b
    fadd v0.2s, v7.2s, v19.2s
    fadd v31.2s, v19.2s, v7.2s
    fadd v0.4s, v7.4s, v19.4s
    fadd v31.4s, v19.4s, v7.4s
    fadd v0.2d, v7.2d, v19.2d
    fadd v31.2d, v19.2d, v7.2d
    fadd s0, s1, s2
    fadd s31, s7, s19
    fadd d0, d1, d2
    fadd d31, d7, d19
    fsub v0.2s, v7.2s, v19.2s
    fsub v31.2s, v19.2s, v7.2s
    fsub v0.4s, v7.4s, v19.4s
    fsub v31.4s, v19.4s, v7.4s
    fsub v0.2d, v7.2d, v19.2d
    fsub v31.2d, v19.2d, v7.2d
    fsub s0, s1, s2
    fsub s31, s7, s19
    fsub d0, d1, d2
    fsub d31, d7, d19
    fmul v0.2s, v7.2s, v19.2s
    fmul v31.2s, v19.2s, v7.2s
    fmul v0.4s, v7.4s, v19.4s
    fmul v31.4s, v19.4s, v7.4s
    fmul v0.2d, v7.2d, v19.2d
    fmul v31.2d, v19.2d, v7.2d
    fmul s0, s1, s2
    fmul s31, s7, s19
    fmul d0, d1, d2
    fmul d31, d7, d19
    fdiv v0.2s, v7.2s, v19.2s
    fdiv v31.2s, v19.2s, v7.2s
    fdiv v0.4s, v7.4s, v19.4s
    fdiv v31.4s, v19.4s, v7.4s
    fdiv v0.2d, v7.2d, v19.2d
    fdiv v31.2d, v19.2d, v7.2d
    fdiv s0, s1, s2
    fdiv s31, s7, s19
    fdiv d0, d1, d2
    fdiv d31, d7, d19
    fmax v0.2s, v7.2s, v19.2s
    fmax v31.2s, v19.2s, v7.2s
    fmax v0.4s, v7.4s, v19.4s
    fmax v31.4s, v19.4s, v7.4s
    fmax v0.2d, v7.2d, v19.2d
    fmax v31.2d, v19.2d, v7.2d
    fmax s0, s1, s2
    fmax s31, s7, s19
    fmax d0, d1, d2
    fmax d31, d7, d19
    fmin v0.2s, v7.2s, v19.2s
    fmin v31.2s, v19.2s, v7.2s
    fmin v0.4s, v7.4s, v19.4s
    fmin v31.4s, v19.4s, v7.4s
    fmin v0.2d, v7.2d, v19.2d
    fmin v31.2d, v19.2d, v7.2d
    fmin s0, s1, s2
    fmin s31, s7, s19
    fmin d0, d1, d2
    fmin d31, d7, d19
    fmaxnm v0.2s, v7.2s, v19.2s
    fmaxnm v31.2s, v19.2s, v7.2s
    fmaxnm v0.4s, v7.4s, v19.4s
    fmaxnm v31.4s, v19.4s, v7.4s
    fmaxnm v0.2d, v7.2d, v19.2d
    fmaxnm v31.2d, v19.2d, v7.2d
    fmaxnm s0, s1, s2
    fmaxnm s31, s7, s19
    fmaxnm d0, d1, d2
    fmaxnm d31, d7, d19
    fminnm v0.2s, v7.2s, v19.2s
    fminnm v31.2s, v19.2s, v7.2s
    fminnm v0.4s, v7.4s, v19.4s
    fminnm v31.4s, v19.4s, v7.4s
    fminnm v0.2d, v7.2d, v19.2d
    fminnm v31.2d, v19.2d, v7.2d
    fminnm s0, s1, s2
    fminnm s31, s7, s19
    fminnm d0, d1, d2
    fminnm d31, d7, d19
    fmla v0.2s, v7.2s, v19.2s
    fmla v31.2s, v19.2s, v7.2s
    fmla v0.4s, v7.4s, v19.4s
    fmla v31.4s, v19.4s, v7.4s
    fmla v0.2d, v7.2d, v19.2d
    fmla v31.2d, v19.2d, v7.2d
    fmls v0.2s, v7.2s, v19.2s
    fmls v31.2s, v19.2s, v7.2s
    fmls v0.4s, v7.4s, v19.4s
    fmls v31.4s, v19.4s, v7.4s
    fmls v0.2d, v7.2d, v19.2d
    fmls v31.2d, v19.2d, v7.2d
    fcmeq v0.2s, v7.2s, v19.2s
    fcmeq v31.2s, v19.2s, v7.2s
    fcmeq v0.4s, v7.4s, v19.4s
    fcmeq v31.4s, v19.4s, v7.4s
    fcmeq v0.2d, v7.2d, v19.2d
    fcmeq v31.2d, v19.2d, v7.2d
    fcmeq s0, s1, s2
    fcmeq s31, s7, s19
    fcmeq d0, d1, d2
    fcmeq d31, d7, d19
    fcmge v0.2s, v7.2s, v19.2s
    fcmge v31.2s, v19.2s, v7.2s
    fcmge v0.4s, v7.4s, v19.4s
    fcmge v31.4s, v19.4s, v7.4s
    fcmge v0.2d, v7.2d, v19.2d
    fcmge v31.2d, v19.2d, v7.2d
    fcmge s0, s1, s2
    fcmge s31, s7, s19
    fcmge d0, d1, d2
    fcmge d31, d7, d19
    fcmgt v0.2s, v7.2s, v19.2s
    fcmgt v31.2s, v19.2s, v7.2s
    fcmgt v0.4s, v7.4s, v19.4s
    fcmgt v31.4s, v19.4s, v7.4s
    fcmgt v0.2d, v7.2d, v19.2d
    fcmgt v31.2d, v19.2d, v7.2d
    fcmgt s0, s1, s2
    fcmgt s31, s7, s19
    fcmgt d0, d1, d2
    fcmgt d31, d7, d19
    fabd v0.2s, v7.2s, v19.2s
    fabd v31.2s, v19.2s, v7.2s
    fabd v0.4s, v7.4s, v19.4s
    fabd v31.4s, v19.4s, v7.4s
    fabd v0.2d, v7.2d, v19.2d
    fabd v31.2d, v19.2d, v7.2d
    fabd s0, s1, s2
    fabd s31, s7, s19
    fabd d0, d1, d2
    fabd d31, d7, d19
    faddp v0.2s, v7.2s, v19.2s
    faddp v31.2s, v19.2s, v7.2s
    faddp v0.4s, v7.4s, v19.4s
    faddp v31.4s, v19.4s, v7.4s
    faddp v0.2d, v7.2d, v19.2d
    faddp v31.2d, v19.2d, v7.2d
    faddp s0, v1.2s
    faddp d3, v7.2d
    fmaxnmp v0.2s, v7.2s, v19.2s
    fmaxnmp v31.2s, v19.2s, v7.2s
    fmaxnmp v0.4s, v7.4s, v19.4s
    fmaxnmp v31.4s, v19.4s, v7.4s
    fmaxnmp v0.2d, v7.2d, v19.2d
    fmaxnmp v31.2d, v19.2d, v7.2d
    fmaxnmp s0, v1.2s
    fmaxnmp d3, v7.2d
    fminnmp v0.2s, v7.2s, v19.2s
    fminnmp v31.2s, v19.2s, v7.2s
    fminnmp v0.4s, v7.4s, v19.4s
    fminnmp v31.4s, v19.4s, v7.4s
    fminnmp v0.2d, v7.2d, v19.2d
    fminnmp v31.2d, v19.2d, v7.2d
    fminnmp s0, v1.2s
    fminnmp d3, v7.2d
    fmaxp v0.2s, v7.2s, v19.2s
    fmaxp v31.2s, v19.2s, v7.2s
    fmaxp v0.4s, v7.4s, v19.4s
    fmaxp v31.4s, v19.4s, v7.4s
    fmaxp v0.2d, v7.2d, v19.2d
    fmaxp v31.2d, v19.2d, v7.2d
    fmaxp s0, v1.2s
    fmaxp d3, v7.2d
    fminp v0.2s, v7.2s, v19.2s
    fminp v31.2s, v19.2s, v7.2s
    fminp v0.4s, v7.4s, v19.4s
    fminp v31.4s, v19.4s, v7.4s
    fminp v0.2d, v7.2d, v19.2d
    fminp v31.2d, v19.2d, v7.2d
    fminp s0, v1.2s
    fminp d3, v7.2d
    fnmul s0, s1, s2
    fnmul s31, s7, s19
    fnmul d0, d1, d2
    fnmul d31, d7, d19
    cnt v0.8b, v7.8b
    cnt v31.8b, v19.8b
    cnt v0.16b, v7.16b
    cnt v31.16b, v19.16b
    not v0.8b, v7.8b
    not v31.8b, v19.8b
    not v0.16b, v7.16b
    not v31.16b, v19.16b
    mvn v0.8b, v7.8b
    mvn v31.8b, v19.8b
    mvn v0.16b, v7.16b
    mvn v31.16b, v19.16b
    rev64 v0.8b, v7.8b
    rev64 v31.8b, v19.8b
    rev64 v0.16b, v7.16b
    rev64 v31.16b, v19.16b
    rev64 v0.4h, v7.4h
    rev64 v31.4h, v19.4h
    rev64 v0.8h, v7.8h
    rev64 v31.8h, v19.8h
    rev64 v0.2s, v7.2s
    rev64 v31.2s, v19.2s
    rev64 v0.4s, v7.4s
    rev64 v31.4s, v19.4s
    rev32 v0.8b, v7.8b
    rev32 v31.8b, v19.8b
    rev32 v0.16b, v7.16b
    rev32 v31.16b, v19.16b
    rev32 v0.4h, v7.4h
    rev32 v31.4h, v19.4h
    rev32 v0.8h, v7.8h
    rev32 v31.8h, v19.8h
    rev16 v0.8b, v7.8b
    rev16 v31.8b, v19.8b
    rev16 v0.16b, v7.16b
    rev16 v31.16b, v19.16b
    neg v0.8b, v7.8b
    neg v31.8b, v19.8b
    neg v0.16b, v7.16b
    neg v31.16b, v19.16b
    neg v0.4h, v7.4h
    neg v31.4h, v19.4h
    neg v0.8h, v7.8h
    neg v31.8h, v19.8h
    neg v0.2s, v7.2s
    neg v31.2s, v19.2s
    neg v0.4s, v7.4s
    neg v31.4s, v19.4s
    neg v0.2d, v7.2d
    neg v31.2d, v19.2d
    abs v0.8b, v7.8b
    abs v31.8b, v19.8b
    abs v0.16b, v7.16b
    abs v31.16b, v19.16b
    abs v0.4h, v7.4h
    abs v31.4h, v19.4h
    abs v0.8h, v7.8h
    abs v31.8h, v19.8h
    abs v0.2s, v7.2s
    abs v31.2s, v19.2s
    abs v0.4s, v7.4s
    abs v31.4s, v19.4s
    abs v0.2d, v7.2d
    abs v31.2d, v19.2d
    cls v0.8b, v7.8b
    cls v31.8b, v19.8b
    cls v0.16b, v7.16b
    cls v31.16b, v19.16b
    cls v0.4h, v7.4h
    cls v31.4h, v19.4h
    cls v0.8h, v7.8h
    cls v31.8h, v19.8h
    cls v0.2s, v7.2s
    cls v31.2s, v19.2s
    cls v0.4s, v7.4s
    cls v31.4s, v19.4s
    clz v0.8b, v7.8b
    clz v31.8b, v19.8b
    clz v0.16b, v7.16b
    clz v31.16b, v19.16b
    clz v0.4h, v7.4h
    clz v31.4h, v19.4h
    clz v0.8h, v7.8h
    clz v31.8h, v19.8h
    clz v0.2s, v7.2s
    clz v31.2s, v19.2s
    clz v0.4s, v7.4s
    clz v31.4s, v19.4s
    rbit v0.8b, v7.8b
    rbit v31.8b, v19.8b
    rbit v0.16b, v7.16b
    rbit v31.16b, v19.16b
    xtn v0.8b, v1.8h
    xtn v2.4h, v3.4s
    xtn v4.2s, v5.2d
    fabs v0.2s, v7.2s
    fabs v31.2s, v19.2s
    fabs v0.4s, v7.4s
    fabs v31.4s, v19.4s
    fabs v0.2d, v7.2d
    fabs v31.2d, v19.2d
    fabs s0, s1
    fabs s31, s7
    fabs d0, d1
    fabs d31, d7
    fneg v0.2s, v7.2s
    fneg v31.2s, v19.2s
    fneg v0.4s, v7.4s
    fneg v31.4s, v19.4s
    fneg v0.2d, v7.2d
    fneg v31.2d, v19.2d
    fneg s0, s1
    fneg s31, s7
    fneg d0, d1
    fneg d31, d7
    fsqrt v0.2s, v7.2s
    fsqrt v31.2s, v19.2s
    fsqrt v0.4s, v7.4s
    fsqrt v31.4s, v19.4s
    fsqrt v0.2d, v7.2d
    fsqrt v31.2d, v19.2d
    fsqrt s0, s1
    fsqrt s31, s7
    fsqrt d0, d1
    fsqrt d31, d7
    frintn v0.2s, v7.2s
    frintn v31.2s, v19.2s
    frintn v0.4s, v7.4s
    frintn v31.4s, v19.4s
    frintn v0.2d, v7.2d
    frintn v31.2d, v19.2d
    frintn s0, s1
    frintn s31, s7
    frintn d0, d1
    frintn d31, d7
    frintp v0.2s, v7.2s
    frintp v31.2s, v19.2s
    frintp v0.4s, v7.4s
    frintp v31.4s, v19.4s
    frintp v0.2d, v7.2d
    frintp v31.2d, v19.2d
    frintp s0, s1
    frintp s31, s7
    frintp d0, d1
    frintp d31, d7
    frintm v0.2s, v7.2s
    frintm v31.2s, v19.2s
    frintm v0.4s, v7.4s
    frintm v31.4s, v19.4s
    frintm v0.2d, v7.2d
    frintm v31.2d, v19.2d
    frintm s0, s1
    frintm s31, s7
    frintm d0, d1
    frintm d31, d7
    frintz v0.2s, v7.2s
    frintz v31.2s, v19.2s
    frintz v0.4s, v7.4s
    frintz v31.4s, v19.4s
    frintz v0.2d, v7.2d
    frintz v31.2d, v19.2d
    frintz s0, s1
    frintz s31, s7
    frintz d0, d1
    frintz d31, d7
    frinta v0.2s, v7.2s
    frinta v31.2s, v19.2s
    frinta v0.4s, v7.4s
    frinta v31.4s, v19.4s
    frinta v0.2d, v7.2d
    frinta v31.2d, v19.2d
    frinta s0, s1
    frinta s31, s7
    frinta d0, d1
    frinta d31, d7
    frintx v0.2s, v7.2s
    frintx v31.2s, v19.2s
    frintx v0.4s, v7.4s
    frintx v31.4s, v19.4s
    frintx v0.2d, v7.2d
    frintx v31.2d, v19.2d
    frintx s0, s1
    frintx s31, s7
    frintx d0, d1
    frintx d31, d7
    frinti v0.2s, v7.2s
    frinti v31.2s, v19.2s
    frinti v0.4s, v7.4s
    frinti v31.4s, v19.4s
    frinti v0.2d, v7.2d
    frinti v31.2d, v19.2d
    frinti s0, s1
    frinti s31, s7
    frinti d0, d1
    frinti d31, d7
    scvtf v0.2s, v7.2s
    scvtf v0.4s, v7.4s
    scvtf v0.2d, v7.2d
    scvtf s3, x0
    scvtf d31, x0
    scvtf s3, w7
    scvtf d31, w7
    scvtf s3, x30
    scvtf d31, x30
    scvtf s3, w19
    scvtf d31, w19
    ucvtf v0.2s, v7.2s
    ucvtf v0.4s, v7.4s
    ucvtf v0.2d, v7.2d
    ucvtf s3, x0
    ucvtf d31, x0
    ucvtf s3, w7
    ucvtf d31, w7
    ucvtf s3, x30
    ucvtf d31, x30
    ucvtf s3, w19
    ucvtf d31, w19
    fcvtzs v0.2s, v7.2s
    fcvtzs v0.4s, v7.4s
    fcvtzs v0.2d, v7.2d
    fcvtzs x0, s3
    fcvtzs x0, d31
    fcvtzs w7, s3
    fcvtzs w7, d31
    fcvtzs x30, s3
    fcvtzs x30, d31
    fcvtzs w19, s3
    fcvtzs w19, d31
    fcvtzu v0.2s, v7.2s
    fcvtzu v0.4s, v7.4s
    fcvtzu v0.2d, v7.2d
    fcvtzu x0, s3
    fcvtzu x0, d31
    fcvtzu w7, s3
    fcvtzu w7, d31
    fcvtzu x30, s3
    fcvtzu x30, d31
    fcvtzu w19, s3
    fcvtzu w19, d31
    fcvtns v0.2s, v7.2s
    fcvtns v0.4s, v7.4s
    fcvtns v0.2d, v7.2d
    fcvtns x0, s3
    fcvtns x0, d31
    fcvtns w7, s3
    fcvtns w7, d31
    fcvtns x30, s3
    fcvtns x30, d31
    fcvtns w19, s3
    fcvtns w19, d31
    fcvtms v0.2s, v7.2s
    fcvtms v0.4s, v7.4s
    fcvtms v0.2d, v7.2d
    fcvtms x0, s3
    fcvtms x0, d31
    fcvtms w7, s3
    fcvtms w7, d31
    fcvtms x30, s3
    fcvtms x30, d31
    fcvtms w19, s3
    fcvtms w19, d31
    fcvtps v0.2s, v7.2s
    fcvtps v0.4s, v7.4s
    fcvtps v0.2d, v7.2d
    fcvtps x0, s3
    fcvtps x0, d31
    fcvtps w7, s3
    fcvtps w7, d31
    fcvtps x30, s3
    fcvtps x30, d31
    fcvtps w19, s3
    fcvtps w19, d31
    fcvtas v0.2s, v7.2s
    fcvtas v0.4s, v7.4s
    fcvtas v0.2d, v7.2d
    fcvtas x0, s3
    fcvtas x0, d31
    fcvtas w7, s3
    fcvtas w7, d31
    fcvtas x30, s3
    fcvtas x30, d31
    fcvtas w19, s3
    fcvtas w19, d31
    addv b0, v7.8b
    addv b0, v7.16b
    addv h0, v7.4h
    addv h0, v7.8h
    addv s0, v7.4s
    addv s31, v31.4s
    umaxv b0, v7.8b
    umaxv b0, v7.16b
    umaxv h0, v7.4h
    umaxv h0, v7.8h
    umaxv s0, v7.4s
    umaxv s31, v31.4s
    uminv b0, v7.8b
    uminv b0, v7.16b
    uminv h0, v7.4h
    uminv h0, v7.8h
    uminv s0, v7.4s
    uminv s31, v31.4s
    smaxv b0, v7.8b
    smaxv b0, v7.16b
    smaxv h0, v7.4h
    smaxv h0, v7.8h
    smaxv s0, v7.4s
    smaxv s31, v31.4s
    sminv b0, v7.8b
    sminv b0, v7.16b
    sminv h0, v7.4h
    sminv h0, v7.8h
    sminv s0, v7.4s
    sminv s31, v31.4s
    uaddlv h0, v7.8b
    uaddlv h0, v7.16b
    uaddlv s0, v7.4h
    uaddlv s31, v31.4h
    uaddlv s0, v7.8h
    uaddlv s31, v31.8h
    uaddlv d0, v7.4s
    saddlv h0, v7.8b
    saddlv h0, v7.16b
    saddlv s0, v7.4h
    saddlv s31, v31.4h
    saddlv s0, v7.8h
    saddlv s31, v31.8h
    saddlv d0, v7.4s
    fmaxnmv s0, v7.4s
    fmaxnmv s31, v31.4s
    fminnmv s0, v7.4s
    fminnmv s31, v31.4s
    fmaxv s0, v7.4s
    fmaxv s31, v31.4s
    fminv s0, v7.4s
    fminv s31, v31.4s
    shl v0.8b, v7.8b, #0
    shl v0.8b, v7.8b, #1
    shl v0.8b, v7.8b, #3
    shl v0.8b, v7.8b, #7
    shl v0.16b, v7.16b, #0
    shl v0.16b, v7.16b, #1
    shl v0.16b, v7.16b, #3
    shl v0.16b, v7.16b, #7
    shl v0.4h, v7.4h, #0
    shl v0.4h, v7.4h, #1
    shl v0.4h, v7.4h, #3
    shl v0.4h, v7.4h, #7
    shl v0.4h, v7.4h, #15
    shl v0.8h, v7.8h, #0
    shl v0.8h, v7.8h, #1
    shl v0.8h, v7.8h, #3
    shl v0.8h, v7.8h, #7
    shl v0.8h, v7.8h, #15
    shl v0.2s, v7.2s, #0
    shl v0.2s, v7.2s, #1
    shl v0.2s, v7.2s, #3
    shl v0.2s, v7.2s, #7
    shl v0.2s, v7.2s, #15
    shl v0.2s, v7.2s, #31
    shl v0.4s, v7.4s, #0
    shl v0.4s, v7.4s, #1
    shl v0.4s, v7.4s, #3
    shl v0.4s, v7.4s, #7
    shl v0.4s, v7.4s, #15
    shl v0.4s, v7.4s, #31
    shl v0.2d, v7.2d, #0
    shl v0.2d, v7.2d, #1
    shl v0.2d, v7.2d, #3
    shl v0.2d, v7.2d, #7
    shl v0.2d, v7.2d, #15
    shl v0.2d, v7.2d, #31
    shl v0.2d, v7.2d, #63
    sshr v0.8b, v7.8b, #1
    sshr v0.8b, v7.8b, #3
    sshr v0.8b, v7.8b, #7
    sshr v0.16b, v7.16b, #1
    sshr v0.16b, v7.16b, #3
    sshr v0.16b, v7.16b, #7
    sshr v0.4h, v7.4h, #1
    sshr v0.4h, v7.4h, #3
    sshr v0.4h, v7.4h, #7
    sshr v0.4h, v7.4h, #15
    sshr v0.8h, v7.8h, #1
    sshr v0.8h, v7.8h, #3
    sshr v0.8h, v7.8h, #7
    sshr v0.8h, v7.8h, #15
    sshr v0.2s, v7.2s, #1
    sshr v0.2s, v7.2s, #3
    sshr v0.2s, v7.2s, #7
    sshr v0.2s, v7.2s, #15
    sshr v0.2s, v7.2s, #31
    sshr v0.4s, v7.4s, #1
    sshr v0.4s, v7.4s, #3
    sshr v0.4s, v7.4s, #7
    sshr v0.4s, v7.4s, #15
    sshr v0.4s, v7.4s, #31
    sshr v0.2d, v7.2d, #1
    sshr v0.2d, v7.2d, #3
    sshr v0.2d, v7.2d, #7
    sshr v0.2d, v7.2d, #15
    sshr v0.2d, v7.2d, #31
    sshr v0.2d, v7.2d, #63
    ushr v0.8b, v7.8b, #1
    ushr v0.8b, v7.8b, #3
    ushr v0.8b, v7.8b, #7
    ushr v0.16b, v7.16b, #1
    ushr v0.16b, v7.16b, #3
    ushr v0.16b, v7.16b, #7
    ushr v0.4h, v7.4h, #1
    ushr v0.4h, v7.4h, #3
    ushr v0.4h, v7.4h, #7
    ushr v0.4h, v7.4h, #15
    ushr v0.8h, v7.8h, #1
    ushr v0.8h, v7.8h, #3
    ushr v0.8h, v7.8h, #7
    ushr v0.8h, v7.8h, #15
    ushr v0.2s, v7.2s, #1
    ushr v0.2s, v7.2s, #3
    ushr v0.2s, v7.2s, #7
    ushr v0.2s, v7.2s, #15
    ushr v0.2s, v7.2s, #31
    ushr v0.4s, v7.4s, #1
    ushr v0.4s, v7.4s, #3
    ushr v0.4s, v7.4s, #7
    ushr v0.4s, v7.4s, #15
    ushr v0.4s, v7.4s, #31
    ushr v0.2d, v7.2d, #1
    ushr v0.2d, v7.2d, #3
    ushr v0.2d, v7.2d, #7
    ushr v0.2d, v7.2d, #15
    ushr v0.2d, v7.2d, #31
    ushr v0.2d, v7.2d, #63
    ssra v0.8b, v7.8b, #1
    ssra v0.8b, v7.8b, #3
    ssra v0.8b, v7.8b, #7
    ssra v0.16b, v7.16b, #1
    ssra v0.16b, v7.16b, #3
    ssra v0.16b, v7.16b, #7
    ssra v0.4h, v7.4h, #1
    ssra v0.4h, v7.4h, #3
    ssra v0.4h, v7.4h, #7
    ssra v0.4h, v7.4h, #15
    ssra v0.8h, v7.8h, #1
    ssra v0.8h, v7.8h, #3
    ssra v0.8h, v7.8h, #7
    ssra v0.8h, v7.8h, #15
    ssra v0.2s, v7.2s, #1
    ssra v0.2s, v7.2s, #3
    ssra v0.2s, v7.2s, #7
    ssra v0.2s, v7.2s, #15
    ssra v0.2s, v7.2s, #31
    ssra v0.4s, v7.4s, #1
    ssra v0.4s, v7.4s, #3
    ssra v0.4s, v7.4s, #7
    ssra v0.4s, v7.4s, #15
    ssra v0.4s, v7.4s, #31
    ssra v0.2d, v7.2d, #1
    ssra v0.2d, v7.2d, #3
    ssra v0.2d, v7.2d, #7
    ssra v0.2d, v7.2d, #15
    ssra v0.2d, v7.2d, #31
    ssra v0.2d, v7.2d, #63
    usra v0.8b, v7.8b, #1
    usra v0.8b, v7.8b, #3
    usra v0.8b, v7.8b, #7
    usra v0.16b, v7.16b, #1
    usra v0.16b, v7.16b, #3
    usra v0.16b, v7.16b, #7
    usra v0.4h, v7.4h, #1
    usra v0.4h, v7.4h, #3
    usra v0.4h, v7.4h, #7
    usra v0.4h, v7.4h, #15
    usra v0.8h, v7.8h, #1
    usra v0.8h, v7.8h, #3
    usra v0.8h, v7.8h, #7
    usra v0.8h, v7.8h, #15
    usra v0.2s, v7.2s, #1
    usra v0.2s, v7.2s, #3
    usra v0.2s, v7.2s, #7
    usra v0.2s, v7.2s, #15
    usra v0.2s, v7.2s, #31
    usra v0.4s, v7.4s, #1
    usra v0.4s, v7.4s, #3
    usra v0.4s, v7.4s, #7
    usra v0.4s, v7.4s, #15
    usra v0.4s, v7.4s, #31
    usra v0.2d, v7.2d, #1
    usra v0.2d, v7.2d, #3
    usra v0.2d, v7.2d, #7
    usra v0.2d, v7.2d, #15
    usra v0.2d, v7.2d, #31
    usra v0.2d, v7.2d, #63
    shrn v0.8b, v1.8h, #1
    shrn v0.8b, v1.8h, #3
    shrn v0.8b, v1.8h, #8
    shrn v0.4h, v1.4s, #1
    shrn v0.4h, v1.4s, #3
    shrn v0.4h, v1.4s, #8
    shrn v0.4h, v1.4s, #16
    shrn v0.2s, v1.2d, #1
    shrn v0.2s, v1.2d, #3
    shrn v0.2s, v1.2d, #8
    shrn v0.2s, v1.2d, #16
    shrn v0.2s, v1.2d, #31
    rshrn v0.8b, v1.8h, #1
    rshrn v0.8b, v1.8h, #3
    rshrn v0.8b, v1.8h, #8
    rshrn v0.4h, v1.4s, #1
    rshrn v0.4h, v1.4s, #3
    rshrn v0.4h, v1.4s, #8
    rshrn v0.4h, v1.4s, #16
    rshrn v0.2s, v1.2d, #1
    rshrn v0.2s, v1.2d, #3
    rshrn v0.2s, v1.2d, #8
    rshrn v0.2s, v1.2d, #16
    rshrn v0.2s, v1.2d, #31
    shrn2 v0.16b, v1.8h, #1
    shrn2 v0.16b, v1.8h, #3
    shrn2 v0.16b, v1.8h, #8
    shrn2 v0.8h, v1.4s, #1
    shrn2 v0.8h, v1.4s, #3
    shrn2 v0.8h, v1.4s, #8
    shrn2 v0.8h, v1.4s, #16
    shrn2 v0.4s, v1.2d, #1
    shrn2 v0.4s, v1.2d, #3
    shrn2 v0.4s, v1.2d, #8
    shrn2 v0.4s, v1.2d, #16
    shrn2 v0.4s, v1.2d, #31
    ushll v0.8h, v1.8b, #1
    ushll v0.8h, v1.8b, #3
    ushll v0.4s, v1.4h, #1
    ushll v0.4s, v1.4h, #3
    ushll v0.4s, v1.4h, #8
    ushll v0.2d, v1.2s, #1
    ushll v0.2d, v1.2s, #3
    ushll v0.2d, v1.2s, #8
    ushll v0.2d, v1.2s, #16
    ushll v0.2d, v1.2s, #31
    sshll v0.8h, v1.8b, #1
    sshll v0.8h, v1.8b, #3
    sshll v0.4s, v1.4h, #1
    sshll v0.4s, v1.4h, #3
    sshll v0.4s, v1.4h, #8
    sshll v0.2d, v1.2s, #1
    sshll v0.2d, v1.2s, #3
    sshll v0.2d, v1.2s, #8
    sshll v0.2d, v1.2s, #16
    sshll v0.2d, v1.2s, #31
    ushll2 v0.8h, v1.16b, #1
    ushll2 v0.8h, v1.16b, #3
    ushll2 v0.4s, v1.8h, #1
    ushll2 v0.4s, v1.8h, #3
    ushll2 v0.4s, v1.8h, #8
    ushll2 v0.2d, v1.4s, #1
    ushll2 v0.2d, v1.4s, #3
    ushll2 v0.2d, v1.4s, #8
    ushll2 v0.2d, v1.4s, #16
    ushll2 v0.2d, v1.4s, #31
    sshll2 v0.8h, v1.16b, #1
    sshll2 v0.8h, v1.16b, #3
    sshll2 v0.4s, v1.8h, #1
    sshll2 v0.4s, v1.8h, #3
    sshll2 v0.4s, v1.8h, #8
    sshll2 v0.2d, v1.4s, #1
    sshll2 v0.2d, v1.4s, #3
    sshll2 v0.2d, v1.4s, #8
    sshll2 v0.2d, v1.4s, #16
    sshll2 v0.2d, v1.4s, #31
    uxtl v0.8h, v1.8b
    uxtl v3.8h, v31.8b
    uxtl v0.4s, v1.4h
    uxtl v3.4s, v31.4h
    uxtl v0.2d, v1.2s
    uxtl v3.2d, v31.2s
    sxtl v0.8h, v1.8b
    sxtl v3.8h, v31.8b
    sxtl v0.4s, v1.4h
    sxtl v3.4s, v31.4h
    sxtl v0.2d, v1.2s
    sxtl v3.2d, v31.2s
    uxtl2 v0.8h, v1.16b
    uxtl2 v3.8h, v31.16b
    uxtl2 v0.4s, v1.8h
    uxtl2 v3.4s, v31.8h
    uxtl2 v0.2d, v1.4s
    uxtl2 v3.2d, v31.4s
    sxtl2 v0.8h, v1.16b
    sxtl2 v3.8h, v31.16b
    sxtl2 v0.4s, v1.8h
    sxtl2 v3.4s, v31.8h
    sxtl2 v0.2d, v1.4s
    sxtl2 v3.2d, v31.4s
    uaddl v0.8h, v1.8b, v2.8b
    uaddl v31.8h, v7.8b, v19.8b
    uaddl v0.4s, v1.4h, v2.4h
    uaddl v31.4s, v7.4h, v19.4h
    uaddl v0.2d, v1.2s, v2.2s
    uaddl v31.2d, v7.2s, v19.2s
    uaddl2 v0.8h, v1.16b, v2.16b
    uaddl2 v31.8h, v7.16b, v19.16b
    uaddl2 v0.4s, v1.8h, v2.8h
    uaddl2 v31.4s, v7.8h, v19.8h
    uaddl2 v0.2d, v1.4s, v2.4s
    uaddl2 v31.2d, v7.4s, v19.4s
    saddl v0.8h, v1.8b, v2.8b
    saddl v31.8h, v7.8b, v19.8b
    saddl v0.4s, v1.4h, v2.4h
    saddl v31.4s, v7.4h, v19.4h
    saddl v0.2d, v1.2s, v2.2s
    saddl v31.2d, v7.2s, v19.2s
    saddl2 v0.8h, v1.16b, v2.16b
    saddl2 v31.8h, v7.16b, v19.16b
    saddl2 v0.4s, v1.8h, v2.8h
    saddl2 v31.4s, v7.8h, v19.8h
    saddl2 v0.2d, v1.4s, v2.4s
    saddl2 v31.2d, v7.4s, v19.4s
    uaddw v0.8h, v1.8h, v2.8b
    uaddw v0.4s, v1.4s, v2.4h
    uaddw v0.2d, v1.2d, v2.2s
    uaddw2 v0.8h, v1.8h, v2.16b
    uaddw2 v0.4s, v1.4s, v2.8h
    uaddw2 v0.2d, v1.2d, v2.4s
    saddw v0.8h, v1.8h, v2.8b
    saddw v0.4s, v1.4s, v2.4h
    saddw v0.2d, v1.2d, v2.2s
    saddw2 v0.8h, v1.8h, v2.16b
    saddw2 v0.4s, v1.4s, v2.8h
    saddw2 v0.2d, v1.2d, v2.4s
    usubl v0.8h, v1.8b, v2.8b
    usubl v31.8h, v7.8b, v19.8b
    usubl v0.4s, v1.4h, v2.4h
    usubl v31.4s, v7.4h, v19.4h
    usubl v0.2d, v1.2s, v2.2s
    usubl v31.2d, v7.2s, v19.2s
    usubl2 v0.8h, v1.16b, v2.16b
    usubl2 v31.8h, v7.16b, v19.16b
    usubl2 v0.4s, v1.8h, v2.8h
    usubl2 v31.4s, v7.8h, v19.8h
    usubl2 v0.2d, v1.4s, v2.4s
    usubl2 v31.2d, v7.4s, v19.4s
    ssubl v0.8h, v1.8b, v2.8b
    ssubl v31.8h, v7.8b, v19.8b
    ssubl v0.4s, v1.4h, v2.4h
    ssubl v31.4s, v7.4h, v19.4h
    ssubl v0.2d, v1.2s, v2.2s
    ssubl v31.2d, v7.2s, v19.2s
    ssubl2 v0.8h, v1.16b, v2.16b
    ssubl2 v31.8h, v7.16b, v19.16b
    ssubl2 v0.4s, v1.8h, v2.8h
    ssubl2 v31.4s, v7.8h, v19.8h
    ssubl2 v0.2d, v1.4s, v2.4s
    ssubl2 v31.2d, v7.4s, v19.4s
    usubw v0.8h, v1.8h, v2.8b
    usubw v0.4s, v1.4s, v2.4h
    usubw v0.2d, v1.2d, v2.2s
    usubw2 v0.8h, v1.8h, v2.16b
    usubw2 v0.4s, v1.4s, v2.8h
    usubw2 v0.2d, v1.2d, v2.4s
    ssubw v0.8h, v1.8h, v2.8b
    ssubw v0.4s, v1.4s, v2.4h
    ssubw v0.2d, v1.2d, v2.2s
    ssubw2 v0.8h, v1.8h, v2.16b
    ssubw2 v0.4s, v1.4s, v2.8h
    ssubw2 v0.2d, v1.2d, v2.4s
    umull v0.8h, v1.8b, v2.8b
    umull v31.8h, v7.8b, v19.8b
    umull v0.4s, v1.4h, v2.4h
    umull v31.4s, v7.4h, v19.4h
    umull v0.2d, v1.2s, v2.2s
    umull v31.2d, v7.2s, v19.2s
    umull2 v0.8h, v1.16b, v2.16b
    umull2 v31.8h, v7.16b, v19.16b
    umull2 v0.4s, v1.8h, v2.8h
    umull2 v31.4s, v7.8h, v19.8h
    umull2 v0.2d, v1.4s, v2.4s
    umull2 v31.2d, v7.4s, v19.4s
    smull v0.8h, v1.8b, v2.8b
    smull v31.8h, v7.8b, v19.8b
    smull v0.4s, v1.4h, v2.4h
    smull v31.4s, v7.4h, v19.4h
    smull v0.2d, v1.2s, v2.2s
    smull v31.2d, v7.2s, v19.2s
    smull2 v0.8h, v1.16b, v2.16b
    smull2 v31.8h, v7.16b, v19.16b
    smull2 v0.4s, v1.8h, v2.8h
    smull2 v31.4s, v7.8h, v19.8h
    smull2 v0.2d, v1.4s, v2.4s
    smull2 v31.2d, v7.4s, v19.4s
    umlal v0.8h, v1.8b, v2.8b
    umlal v31.8h, v7.8b, v19.8b
    umlal v0.4s, v1.4h, v2.4h
    umlal v31.4s, v7.4h, v19.4h
    umlal v0.2d, v1.2s, v2.2s
    umlal v31.2d, v7.2s, v19.2s
    umlal2 v0.8h, v1.16b, v2.16b
    umlal2 v31.8h, v7.16b, v19.16b
    umlal2 v0.4s, v1.8h, v2.8h
    umlal2 v31.4s, v7.8h, v19.8h
    umlal2 v0.2d, v1.4s, v2.4s
    umlal2 v31.2d, v7.4s, v19.4s
    smlal v0.8h, v1.8b, v2.8b
    smlal v31.8h, v7.8b, v19.8b
    smlal v0.4s, v1.4h, v2.4h
    smlal v31.4s, v7.4h, v19.4h
    smlal v0.2d, v1.2s, v2.2s
    smlal v31.2d, v7.2s, v19.2s
    smlal2 v0.8h, v1.16b, v2.16b
    smlal2 v31.8h, v7.16b, v19.16b
    smlal2 v0.4s, v1.8h, v2.8h
    smlal2 v31.4s, v7.8h, v19.8h
    smlal2 v0.2d, v1.4s, v2.4s
    smlal2 v31.2d, v7.4s, v19.4s
    pmull v0.8h, v1.8b, v2.8b
    pmull v31.8h, v7.8b, v19.8b
    pmull2 v0.8h, v1.16b, v2.16b
    pmull2 v31.8h, v7.16b, v19.16b
    dup v0.16b, v1.b[1]
    dup v31.16b, v7.b[0]
    dup v0.16b, w3
    dup v0.8b, v1.b[1]
    dup v31.8b, v7.b[0]
    dup v0.8b, w3
    dup v0.8h, v1.h[1]
    dup v31.8h, v7.h[0]
    dup v0.8h, w3
    dup v0.4s, v1.s[1]
    dup v31.4s, v7.s[0]
    dup v0.4s, w3
    dup v0.2s, v1.s[1]
    dup v31.2s, v7.s[0]
    dup v0.2s, w3
    dup v0.2d, v1.d[1]
    dup v31.2d, v7.d[0]
    dup v0.2d, x3
    dup s0, v1.s[1]
    dup d3, v4.d[1]
    dup b0, v1.b[15]
    dup h0, v1.h[7]
    umov w0, v1.s[1]
    umov x0, v1.d[1]
    umov w3, v31.b[15]
    umov w3, v7.h[7]
    smov w3, v31.b[15]
    smov w3, v7.h[7]
    smov x7, v19.s[3]
    smov x7, v19.h[1]
    smov x3, v1.b[2]
    ins v0.s[1], w3
    ins v0.d[1], x3
    ins v0.b[15], w7
    ins v0.s[1], v1.s[2]
    ins v31.d[0], v7.d[1]
    ins v3.h[7], v4.h[0]
    mov v0.16b, v1.16b
    mov v31.8b, v7.8b
    mov x0, v1.d[1]
    mov w0, v1.s[3]
    mov v0.s[1], w3
    mov v0.d[0], x7
    mov v0.s[1], v1.s[2]
    mov s0, v1.s[1]
    mov d3, v4.d[1]
    movi v0.2d, #0
    movi v31.2d, #0xff00ff00ff00ff00
    movi d0, #0
    movi d7, #0xffffffffffffffff
    movi v0.16b, #0x41
    movi v0.8b, #255
    movi v0.4s, #1
    movi v0.4s, #1, lsl #8
    movi v0.4s, #7, lsl #24
    movi v0.2s, #9, lsl #16
    movi v0.8h, #3
    movi v0.4h, #3, lsl #8
    tbl v0.16b, {v1.16b}, v2.16b
    tbl v0.8b, {v1.16b}, v2.8b
    tbl v0.16b, {v1.16b, v2.16b}, v3.16b
    tbl v0.16b, {v30.16b, v31.16b}, v3.16b
    tbl v0.16b, {v1.16b, v2.16b, v3.16b, v4.16b}, v5.16b
    tbl v0.16b, {v1.16b-v3.16b}, v5.16b
    tbx v0.16b, {v1.16b}, v2.16b
    tbx v0.8b, {v1.16b}, v2.8b
    tbx v0.16b, {v1.16b, v2.16b}, v3.16b
    tbx v0.16b, {v30.16b, v31.16b}, v3.16b
    tbx v0.16b, {v1.16b, v2.16b, v3.16b, v4.16b}, v5.16b
    tbx v0.16b, {v1.16b-v3.16b}, v5.16b
    ext v0.16b, v1.16b, v2.16b, #3
    ext v31.8b, v7.8b, v19.8b, #7
    ext v0.16b, v1.16b, v2.16b, #15
    fmadd s0, s1, s2, s3
    fmadd s31, s7, s19, s4
    fmadd d0, d1, d2, d3
    fmadd d31, d7, d19, d4
    fmsub s0, s1, s2, s3
    fmsub s31, s7, s19, s4
    fmsub d0, d1, d2, d3
    fmsub d31, d7, d19, d4
    fnmadd s0, s1, s2, s3
    fnmadd s31, s7, s19, s4
    fnmadd d0, d1, d2, d3
    fnmadd d31, d7, d19, d4
    fnmsub s0, s1, s2, s3
    fnmsub s31, s7, s19, s4
    fnmsub d0, d1, d2, d3
    fnmsub d31, d7, d19, d4
    fcmp s0, s1
    fcmp s31, s7
    fcmp s3, #0.0
    fcmp d0, d1
    fcmp d31, d7
    fcmp d3, #0.0
    fcmpe s0, s1
    fcmpe s31, s7
    fcmpe s3, #0.0
    fcmpe d0, d1
    fcmpe d31, d7
    fcmpe d3, #0.0
    fcsel s0, s1, s2, eq
    fcsel s0, s1, s2, ne
    fcsel s0, s1, s2, mi
    fcsel s0, s1, s2, gt
    fcsel s0, s1, s2, ge
    fcsel s0, s1, s2, lt
    fcsel s0, s1, s2, le
    fcsel s0, s1, s2, hi
    fcsel d0, d1, d2, eq
    fcsel d0, d1, d2, ne
    fcsel d0, d1, d2, mi
    fcsel d0, d1, d2, gt
    fcsel d0, d1, d2, ge
    fcsel d0, d1, d2, lt
    fcsel d0, d1, d2, le
    fcsel d0, d1, d2, hi
    fmov d0, x1
    fmov x0, d1
    fmov s0, w1
    fmov w0, s1
    fmov d0, d1
    fmov s31, s7
    fmov d0, #1.0
    fmov s0, #-2.5
    fmov d3, #0.125
    fmov s1, #31.0
    fmov v0.4s, #1.0
    fmov v0.2d, #-0.5
    fmov v0.2s, #2.0
    fcvt s0, d1
    fcvt d0, s1
    fcvt h0, s1
    fcvt s0, h1
    fcvt h0, d1
    fcvt d0, h1
    fcvt s31, d7
