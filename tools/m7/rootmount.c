// SPDX-License-Identifier: GPL-2.0-only
/*
 * Mount the M7 network root from the initramfs.
 *
 * The kernel NFS client takes the same text options that mount.nfs would
 * translate, so mount(2) is enough. This is freestanding on purpose: the
 * ramdisk carries no libc, and the cross toolchain used for the kernel build
 * has no target headers either.
 *
 * Usage: m7-rootmount <server:path> <target> <options>
 */

#define NR_EXIT		1
#define NR_WRITE	4
#define NR_MOUNT	21

static long syscall3(long number, long a0, long a1, long a2)
{
	register long r0 __asm__("r0") = a0;
	register long r1 __asm__("r1") = a1;
	register long r2 __asm__("r2") = a2;
	register long r7 __asm__("r7") = number;

	__asm__ volatile("svc 0"
			 : "+r"(r0)
			 : "r"(r1), "r"(r2), "r"(r7)
			 : "memory", "cc", "ip");
	return r0;
}

static long syscall5(long number, long a0, long a1, long a2, long a3, long a4)
{
	register long r0 __asm__("r0") = a0;
	register long r1 __asm__("r1") = a1;
	register long r2 __asm__("r2") = a2;
	register long r3 __asm__("r3") = a3;
	register long r4 __asm__("r4") = a4;
	register long r7 __asm__("r7") = number;

	__asm__ volatile("svc 0"
			 : "+r"(r0)
			 : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7)
			 : "memory", "cc", "ip");
	return r0;
}

static unsigned long text_len(const char *text)
{
	unsigned long len = 0;

	while (text[len])
		len++;
	return len;
}

static void fail(const char *text)
{
	syscall3(NR_WRITE, 2, (long)text, text_len(text));
	syscall3(NR_EXIT, 1, 1, 0);
	__builtin_unreachable();
}

/*
 * The initramfs has no errno table, so report the raw number: -22 is an
 * option the parser rejected, -13 means the export refused us.
 */
static void fail_mount(long ret)
{
	char digits[24];
	unsigned long value = 0 - ret;
	int pos = sizeof(digits) - 1;

	digits[pos] = '\n';
	while (pos > 0) {
		digits[--pos] = '0' + value % 10;
		value /= 10;
		if (!value)
			break;
	}
	{
		static const char prefix[] = "m7-rootmount: mount failed: -";

		syscall3(NR_WRITE, 2, (long)prefix, text_len(prefix));
	}
	syscall3(NR_WRITE, 2, (long)&digits[pos],
		 (long)(sizeof(digits) - pos));
	syscall3(NR_EXIT, 1, 1, 0);
	__builtin_unreachable();
}

/*
 * The process entry has argc at sp and argv right above it. Read that through
 * sp in a naked entry: a normal prologue would already have moved the stack.
 */
/* Called from the naked entry below, so it cannot be static. */
void run(unsigned long *stack);

__attribute__((naked)) void _start(void)
{
	__asm__ volatile("mov r0, sp\n\tb run\n");
}

void run(unsigned long *stack)
{
	long argc = (long)stack[0];
	char **argv = (char **)(stack + 1);
	long ret;

	if (argc != 4)
		fail("usage: m7-rootmount <server:path> <target> <options>\n");

	/*
	 * No flags: read-write is the default without MS_RDONLY, and the
	 * initramfs passes no "rw" token the NFS parser would reject.
	 */
	ret = syscall5(NR_MOUNT, (long)argv[1], (long)argv[2], (long)"nfs",
		       0, (long)argv[3]);
	if (ret < 0)
		fail_mount(ret);

	syscall3(NR_EXIT, 0, 0, 0);
	__builtin_unreachable();
}
