// SPDX-License-Identifier: GPL-2.0-only
/*
 * Load a zImage with an appended DTB and an embedded initramfs, then kexec
 * into it. The M7 bootloader cannot be reached without a keypress, so test
 * kernels are started from the running image instead of being flashed. A
 * crashed test kernel falls back to the flashed image through the watchdog.
 */
#define LOAD_ADDRESS	0x80608000UL
#define MAX_IMAGE	(32UL * 1024 * 1024)
#define PAGE_MASK_4K	0xfffUL

#define NR_exit		1
#define NR_read		3
#define NR_write	4
#define NR_open		5
#define NR_close	6
#define NR_sync		36
#define NR_reboot	88
#define NR_kexec_load	347

#define KEXEC_ARCH_ARM	(40UL << 16)
#define REBOOT_MAGIC1	0xfee1dead
#define REBOOT_MAGIC2	0x28121969
#define REBOOT_KEXEC	0x45584543

struct kexec_segment {
	const void *buf;
	unsigned long bufsz;
	unsigned long mem;
	unsigned long memsz;
};

static unsigned char image[MAX_IMAGE] __attribute__((aligned(4096)));

static long syscall4(long number, long a0, long a1, long a2, long a3)
{
	register long r0 __asm__("r0") = a0;
	register long r1 __asm__("r1") = a1;
	register long r2 __asm__("r2") = a2;
	register long r3 __asm__("r3") = a3;
	register long r7 __asm__("r7") = number;

	__asm__ volatile("svc 0"
			 : "+r"(r0)
			 : "r"(r1), "r"(r2), "r"(r3), "r"(r7)
			 : "memory", "cc", "ip");
	return r0;
}

static void say(const char *text)
{
	long length = 0;

	while (text[length])
		length++;
	syscall4(NR_write, 2, (long)text, length, 0);
}

/* No division: the libc-free build has no __aeabi_idivmod. */
static void say_number(long value)
{
	static const long place[] = { 1000, 100, 10, 1 };
	char digits[5];
	int i, n = 0;

	for (i = 0; i < 4; i++) {
		char digit = '0';

		while (value >= place[i]) {
			value -= place[i];
			digit++;
		}
		if (n || digit != '0' || i == 3)
			digits[n++] = digit;
	}
	digits[n] = 0;
	say(digits);
}

static __attribute__((noreturn)) void fail(const char *text)
{
	say(text);
	syscall4(NR_exit, 1, 0, 0, 0);
	__builtin_unreachable();
}

/* The ELF entry receives argc and argv on the stack, not in r0. */
__asm__(".global _start\n"
	"_start:\n"
	"\tmov r0, sp\n"
	"\tbl start_c\n");

void start_c(long *stack)
{
	long argc = stack[0];
	const char *path = argc > 1 ? (const char *)stack[2] : 0;
	unsigned long size = 0;
	struct kexec_segment segment;
	long fd, got;

	if (!path)
		fail("usage: m7-kexec IMAGE\n");
	fd = syscall4(NR_open, (long)path, 0, 0, 0);
	if (fd < 0)
		fail("m7-kexec: cannot open image\n");
	while ((got = syscall4(NR_read, fd, (long)image + size,
			       MAX_IMAGE - size, 0)) > 0)
		size += got;
	syscall4(NR_close, fd, 0, 0, 0);
	if (got < 0 || !size || size >= MAX_IMAGE)
		fail("m7-kexec: bad image size\n");

	segment.buf = image;
	segment.bufsz = size;
	segment.mem = LOAD_ADDRESS;
	segment.memsz = (size + PAGE_MASK_4K) & ~PAGE_MASK_4K;
	got = syscall4(NR_kexec_load, LOAD_ADDRESS, 1, (long)&segment,
		       KEXEC_ARCH_ARM);
	if (got < 0) {
		say("m7-kexec: kexec_load failed, errno ");
		say_number(-got);
		fail("\n");
	}

	say("m7-kexec: image loaded, jumping\n");
	syscall4(NR_sync, 0, 0, 0, 0);
	syscall4(NR_reboot, REBOOT_MAGIC1, REBOOT_MAGIC2, REBOOT_KEXEC, 0);
	fail("m7-kexec: reboot(KEXEC) returned\n");
}
