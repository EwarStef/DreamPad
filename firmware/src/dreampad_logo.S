.section .rodata.embedded,"a",@progbits
.balign 4
.global dreampad_logo_start
dreampad_logo_start:
.incbin "src\\dreampad_logo.bin"
