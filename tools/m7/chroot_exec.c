// SPDX-License-Identifier: GPL-2.0-only
/*
 * Replace this process with the network root's init.
 *
 * A shell forks for every external command inside a script, so a chroot started
 * from an init script is a child of PID 1 and the new init is never PID 1.
 * systemd notices that: invoked as "init" while not being PID 1, it switches to
 * telinit compatibility and answers "init: required argument missing."
 * (src/systemctl/systemctl-compat-telinit.c), then exits 1 — the exact failure
 * of probe 142. The handover therefore execs this helper, which moves the new
 * root onto /, does chroot(2), chdir("/") and execve(2) in the same process:
 * the PID never changes and PID 1
 * itself becomes the new init.
 *
 * Freestanding on purpose: the initramfs carries no libc and the kernel's cross
 * toolchain has no target headers. Failures report the raw -errno, because
 * there is no message table either.
 *
 * Usage: m7-chroot-exec <newroot> <newinit> [args...]
 */

#define NR_EXIT		1
#define NR_WRITE	4
#define NR_EXECVE	11
#define NR_CHDIR	12
#define NR_MOUNT	21
/* ARM EABI numbers from arch/arm/tools/syscall.tbl; 23 there is setuid16. */
#define NR_CHROOT	61
#define MS_MOVE		8192

static long syscall1(long number, long a0)
{
	register long r0 __asm__("r0") = a0;
	register long r7 __asm__("r7") = number;

	__asm__ volatile("svc 0"
			 : "+r"(r0)
			 : "r"(r7)
			 : "memory", "cc", "ip");
	return r0;
}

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

/*
 * The handover opens fd 8 to /dev/kmsg, and the kernel log is the only channel
 * the pstore keeps. Each write there is one record and /dev/kmsg rate-limits
 * user writes: probe 143 lost the errno of a two-part message that way. So
 * the whole line goes out in one write, to stderr and to fd 8, errors ignored.
 */
static void report(const char *what, long ret)
{
	char line[128];
	char digits[12];
	unsigned long value = 0 - ret;
	unsigned long len = 0;
	int pos = sizeof(digits);

	do {
		digits[--pos] = '0' + value % 10;
		value /= 10;
	} while (value && pos > 0);
	while (*what && len < sizeof(line) - sizeof(digits) - 1)
		line[len++] = *what++;
	while (pos < (int)sizeof(digits))
		line[len++] = digits[pos++];
	line[len++] = '\n';
	syscall3(NR_WRITE, 2, (long)line, (long)len);
	syscall3(NR_WRITE, 8, (long)line, (long)len);
}

static void fail(const char *what, long ret)
{
	report(what, ret);
	syscall1(NR_EXIT, 1);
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
	char **envp = &argv[argc + 1];
	long ret;

	if (argc < 3)
		fail("usage: m7-chroot-exec <newroot> <newinit> [args...]: -", -22);

	/*
	 * A bare chroot leaves every process "chrooted", and the kernel refuses
	 * user namespaces there (current_chrooted()), so bubblewrap fails even
	 * for root. Move the new root onto / first, as util-linux switch_root
	 * does. A failed move only costs the namespaces: fall back to the plain
	 * chroot rather than stopping the boot.
	 */
	ret = syscall1(NR_CHDIR, (long)argv[1]);
	if (ret < 0)
		fail("m7-chroot-exec: chdir to the new root failed: -", ret);
	ret = syscall5(NR_MOUNT, (long)".", (long)"/", 0, MS_MOVE, 0);
	if (ret == 0)
		ret = syscall1(NR_CHROOT, (long)".");
	else {
		report("m7-chroot-exec: move to / failed, plain chroot: -", ret);
		ret = syscall1(NR_CHROOT, (long)argv[1]);
	}
	if (ret < 0)
		fail("m7-chroot-exec: chroot failed: -", ret);

	ret = syscall1(NR_CHDIR, (long)"/");
	if (ret < 0)
		fail("m7-chroot-exec: chdir failed: -", ret);

	/*
	 * No fork: on success this process is the new init and keeps its PID.
	 * The environment is the initramfs' own, which is all the new root
	 * needs to start; systemd replaces it with its own defaults.
	 */
	ret = syscall3(NR_EXECVE, (long)argv[2], (long)&argv[2], (long)envp);
	fail("m7-chroot-exec: exec failed: -", ret);
}
