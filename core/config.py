"""
EduLink settings. Everything you may want to tune is here.

Normal mode : real calendar, real school week (Mon-Fri).
Demo mode   : python main.py --demo   -> one "school day" lasts a few minutes, so a
              whole week of rotation can be shown with 3-4 people in about 25 minutes.
"""

import time
from dataclasses import dataclass, field
from datetime import date, timedelta


@dataclass
class Settings:
    demo: bool = False
    db_path: str = "data/edulink.db"

    # ---- weekly rotation
    school_weekdays: tuple = (0, 1, 2, 3, 4)               # Monday=0 ... Friday=4
    questions_per_week: dict = field(default_factory=lambda: {1: 1, 2: 2, 3: 3})
    tier_share: float = 1 / 3                              # top third / bottom third

    # ---- scoring (looks at the last `lookback_days` days)
    lookback_days: int = 28
    w_performance: float = 0.6                             # answer quality
    w_attention: float = 0.4                               # time spent attentive
    prior_perf: float = 0.5                                # starting guess, so 1 answer cannot swing a rank
    prior_perf_weight: float = 2.0                         # worth "2 imaginary questions"
    prior_att: float = 0.7
    prior_att_seconds: float = 600.0                       # worth "10 imaginary minutes"
    min_observed_s: float = 900.0                          # evidence needed before a student is ranked
    min_answered: int = 2

    # ---- robot behaviour
    min_gap_s: float = 240.0                               # at most 1 scheduled question per 4 minutes
    first_question_delay_s: float = 60.0
    student_retry_gap_s: float = 900.0                     # same student is not re-asked sooner than this
    answer_timeout_s: float = 45.0
    max_attempts: int = 2                                  # unanswered twice -> recorded as "no answer"
    present_within_s: float = 15.0                         # student counts as present if seen this recently

    demo_day_minutes: float = 5.0

    # ---- EduLink devices (phone page / ESP32, see core/hub.py)
    hub_port: int = 8765
    device_online_s: float = 45.0                          # no heartbeat for this long -> offline
    alert_mode: str = "device"                             # device: private nudge when the device is
                                                           #   online, spoken aloud otherwise
                                                           # speak: always aloud ; both: both
    speak_device_feedback: bool = True                     # robot also says the verdict out loud


def make_settings(demo=False):
    s = Settings(demo=demo)
    if demo:
        s.db_path = "data/edulink_demo.db"
        s.min_observed_s = 90.0
        s.min_answered = 1
        s.prior_att_seconds = 120.0
        s.min_gap_s = 30.0
        s.first_question_delay_s = 15.0
        s.student_retry_gap_s = 60.0
    return s


class Clock:
    """Real date in normal mode. In demo mode a 'day' is a few minutes and weekends are skipped."""

    def __init__(self, settings):
        self.s = settings
        self.t0 = time.time()
        today = date.today()
        self.base = today - timedelta(days=today.weekday())     # Monday of this week

    def today(self):
        if not self.s.demo:
            return date.today()
        i = int((time.time() - self.t0) / (self.s.demo_day_minutes * 60))
        return self.base + timedelta(days=(i // 5) * 7 + (i % 5))


# What the vision engine's "activity" text means for the statistics.
# attentive -> counts as paying attention; sleepy/phone/away -> off-task;
# laugh/eyes -> neutral (a joke or a long blink should not punish anyone).
def category_for(activity):
    a = (activity or "").lower()
    if "sleepy" in a:
        return "sleepy"
    if "phone" in a:
        return "phone"
    if "looking away" in a:
        return "away"
    if "laugh" in a:
        return "laugh"
    if "eyes closed" in a:
        return "eyes"
    if "attentive" in a or "reading" in a or "working" in a:
        return "attentive"
    return "other"


CATEGORY_COLUMN = {
    "attentive": "attentive_s", "sleepy": "sleepy_s", "phone": "phone_s",
    "away": "away_s", "laugh": "laugh_s", "eyes": "eyes_s", "other": "other_s",
}
