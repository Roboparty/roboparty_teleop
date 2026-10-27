"""Small read-only summaries of source counters and successful ROS calls."""

from ..contracts.frames import CHANNELS
from ..contracts.targets import LinkMetrics


class LinkMonitor:
    def __init__(self):
        self.baselines = {}
        self.rates = {}

    def _rate(self, key, count, epoch, now):
        previous = self.baselines.get(key)
        if previous is None or previous[0] != epoch or count < previous[1]:
            self.baselines[key] = (epoch, count, now)
            self.rates[key] = None
        elif now - previous[2] >= 1_000_000_000:
            self.rates[key] = (count - previous[1]) * 1e9 / (now - previous[2])
            self.baselines[key] = (epoch, count, now)
        return self.rates[key]

    def snapshot(self, policy, decision, ros, now):
        rows = []
        for index, channel in enumerate(CHANNELS):
            frame = policy.inputs.get(channel)
            fresh = bool(frame and frame.valid and channel not in policy.failures
                         and 0 <= now - frame.received_ns <= policy.timeouts[channel])
            epoch = frame.generation if fresh else None
            input_hz = self._rate((channel, "input"), frame.sequence if fresh else 0, epoch, now)
            count, published_ns, stamp = ros.measurements[channel] if ros else (0, 0, None)
            permitted = bool(ros and decision.allowed[index])
            output_hz = self._rate((channel, "output"), count, (permitted, policy.mode, epoch), now)
            recent = published_ns > 0 and 0 <= now - published_ns < policy.lease_ns
            latency = None
            if ros is None:
                state = "ROS 未启用"
            elif not policy.enabled:
                state = "发布许可关闭"
            elif not permitted:
                state = "等待重新跟随" if policy.fresh(channel, now) else "输入 / 结果不可用"
            elif not recent:
                state = "等待发布"
            elif policy.mode == "stand":
                state = "站姿输出"
            elif decision.input_stamps[index] is None:
                state = "过渡中"
            elif stamp is not None and stamp[0] == epoch:
                latency = (published_ns - stamp[1]) / 1e6
                state = "跟随输出"
            else:
                state = "等待跟随输出"
            rows.append(LinkMetrics(channel, input_hz if fresh else 0.0,
                                    frame.received_ns if frame and frame.valid else None,
                                    output_hz if permitted else 0.0, latency, state))
        return tuple(rows)
