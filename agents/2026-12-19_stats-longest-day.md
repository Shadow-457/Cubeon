# Fixed longest play day stat

Changed the Stats overview card to calculate **Longest play day** from the
stored per-day playtime buckets. Multiple launches on the same date now add
together, so a 3h 34m day is shown as 3h 34m instead of the longest individual
session. Added a regression covering split launches and verified the activity
and Stats suite passes.
