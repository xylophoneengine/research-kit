// Several older tests give the days of timestamps written at +01:00 as plain strings, so they
// need a time zone near that one: far east or west (+14, -11) a 09:00+01:00 stamp falls on
// another local day (DB-198). The default is Europe/Berlin; an explicit TZ in the environment
// wins (the day-slice tests compute their expected day from Date and hold in any zone; the
// minutes of a local time are computed too, so half-hour zones such as Asia/Kolkata pass, DB-210).
process.env.TZ ??= "Europe/Berlin"
