/** Owns one view's idle lifecycle. Heartbeats never count as human activity. */
class IdleSession {
  constructor({ report, save, disconnect, changed, now = Date.now }) {
    Object.assign(this, { report, save, disconnect, changed, now });
    this.policy = undefined;
    this.lastActivity = this.now();
    this.revision = 0;
    this.presenting = false;
    this._state = "stopped";
    this.sending = false;
    this.activityPending = false;
    this.generation = 0;
    this.lastAnnouncement = "";
  }
  publish(next, error = "") {
    this._state = next;
    const remaining = this.policy
      ? Math.max(
          0,
          Math.ceil(
            this.policy.pauseSeconds - (this.now() - this.lastActivity) / 1000,
          ),
        )
      : 0;
    const announcement = JSON.stringify([
      this._state,
      error,
      this._state === "warning" ? Math.ceil(remaining / 60) : 0,
    ]);
    if (announcement === this.lastAnnouncement) return;
    this.lastAnnouncement = announcement;
    this.changed({ state: this._state, error, remaining });
  }
  active() {
    if (["stopped", "paused", "disconnecting"].includes(this._state)) return;
    this.lastActivity = this.now();
    this.revision += 1;
    this.activityPending = true;
    if (this._state !== "saving") this.publish("active");
  }
  async heartbeat() {
    if (
      this.sending ||
      ["stopped", "paused", "disconnecting"].includes(this._state)
    )
      return;
    this.sending = true;
    const epoch = this.generation;
    const activity = this.activityPending;
    this.activityPending = false;
    try {
      const result = await this.report({
        active: activity,
        presenting: this.presenting,
      });
      if (epoch === this.generation && result.state === "paused") this.paused();
    } catch {
      if (epoch === this.generation) this.activityPending ||= activity;
      // The context poll owns connection errors; never infer save success here.
    } finally {
      if (epoch === this.generation) this.sending = false;
    }
  }
  paused() {
    this.generation += 1;
    this.publish("paused");
  }
  async suspend() {
    if (!["active", "away", "warning", "blocked"].includes(this._state)) return;
    const epoch = this.generation;
    const inputRevision = this.revision;
    this.publish("saving");
    try {
      await this.save();
      if (epoch !== this.generation) return;
      if (this.revision !== inputRevision || this.presenting) {
        this.publish("active");
        return;
      }
      this.publish("disconnecting");
      await this.disconnect();
      if (epoch === this.generation) this.paused();
    } catch (error) {
      if (epoch === this.generation) this.publish("blocked", error.message);
    }
  }
  start(value) {
    this.generation += 1;
    this.sending = false;
    this.policy = value;
    this.lastActivity = this.now();
    this.presenting = false;
    this.activityPending = true;
    this.publish("active");
  }
  stop() {
    this.generation += 1;
    this.sending = false;
    this.publish("stopped");
  }
  async observe(activity, slideshow) {
    if (["stopped", "paused", "disconnecting"].includes(this._state)) return;
    if (activity || slideshow || this.presenting !== slideshow) this.active();
    this.presenting = slideshow;
    await this.heartbeat();
  }
  tick() {
    if (
      !this.policy ||
      this.presenting ||
      !["active", "away", "warning"].includes(this._state)
    )
      return;
    const idleSeconds = (this.now() - this.lastActivity) / 1000;
    if (idleSeconds >= this.policy.pauseSeconds) void this.suspend();
    else
      this.publish(
        idleSeconds >= this.policy.warningSeconds
          ? "warning"
          : idleSeconds >= this.policy.awaySeconds
            ? "away"
            : "active",
      );
  }
  get state() {
    return this._state;
  }
  retry() {
    return this.suspend();
  }
}
export function createIdleSession(options) {
  return new IdleSession(options);
}
