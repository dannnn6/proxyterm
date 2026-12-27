package io.github.dannnn6.proxyterm;

/** Shutdown happens off the UI thread. The child holds the last TUN descriptor. */
final class ChildProcess {
    private ChildProcess() {}

    static void stop(Process child) {
        if (child == null || !child.isAlive()) return;
        boolean interrupted = Thread.interrupted();
        child.destroyForcibly();
        while (child.isAlive()) {
            try {
                child.waitFor();
            } catch (InterruptedException stopped) {
                interrupted = true;
            }
        }
        if (interrupted) Thread.currentThread().interrupt();
    }
}
