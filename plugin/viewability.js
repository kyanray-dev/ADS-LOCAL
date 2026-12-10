// Shared by the extension and the standalone chat demo. One callback per observed placement.
class AdImpressions {
  constructor(report) {
    this.pending = new Map();
    const trackVisibility = "trackVisibility" in IntersectionObserver.prototype;
    this.observer = new IntersectionObserver(entries => {
      if (document.hidden) return;
      for (const entry of entries) {
        const element = entry.target;
        if (!this.pending.has(element) || !element.isConnected || !entry.isIntersecting ||
            entry.intersectionRatio < 0.5 || (trackVisibility && !entry.isVisible)) continue;
        const value = this.pending.get(element);
        this.pending.delete(element);
        this.observer.unobserve(element);
        report(element, value);
      }
    }, { threshold: 0.5, trackVisibility, delay: 100 });
    document.addEventListener("visibilitychange", () => {
      this.observer.disconnect();
      this.observer.takeRecords();
      if (!document.hidden) {
        for (const element of this.pending.keys()) this.observer.observe(element);
      }
    });
  }

  observe(element, value) {
    this.pending.set(element, value);
    if (!document.hidden) this.observer.observe(element);
  }

  prune() {
    for (const element of this.pending.keys()) {
      if (!element.isConnected) {
        this.observer.unobserve(element);
        this.pending.delete(element);
      }
    }
  }

  clear() {
    this.pending.clear();
    this.observer.disconnect();
    this.observer.takeRecords();
  }
}
