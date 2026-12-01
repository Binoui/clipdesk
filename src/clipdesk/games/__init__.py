"""What each game adds to the clip desk: its own logs, read into a timeline.

A game gives one object with `build(t0, dur)`: everything its logs say happened from wall-clock t0 to
t0 + dur, with times in seconds from t0. The keys are the lanes the page draws: location, loading, fights,
group, heat and moments.
"""
