fn main() -> std::process::ExitCode {
    // Mint's system monitor reads the main thread name from /proc. Keep this
    // out of the GTK module, which runs inside the user's editor.
    #[cfg(target_os = "linux")]
    unsafe {
        // The kernel copies at most 16 bytes, including the terminating NUL.
        // Failure to set a display name must not prevent startup.
        libc::prctl(
            libc::PR_SET_NAME,
            c"RЯ Switch".as_ptr(),
            0 as libc::c_ulong,
            0 as libc::c_ulong,
            0 as libc::c_ulong,
        );
    }
    layout_switcher::run()
}
