/**
 * Jarvis: įvykių kūrimas jūsų Google kalendoriuje (nemokamai, be Google Cloud projekto).
 *
 * 1. Atidarykite https://script.google.com → „Naujas projektas“, ištrinkite viską ir įklijuokite šį failą.
 * 2. Žemiau KEY pakeiskite ilgu atsitiktiniu tekstu (tą patį įrašykite į .env: JARVIS_CALENDAR_SCRIPT_KEY).
 *    Sugeneruoti: python -c "import secrets; print(secrets.token_urlsafe(24))"
 * 3. „Diegti“ → „Naujas diegimas“ → tipas „Žiniatinklio programa“:
 *    „Vykdyti kaip“: Aš, „Kas turi prieigą“: Bet kas. Leiskite prieigą prie kalendoriaus.
 * 4. Nukopijuokite žiniatinklio programos URL (baigiasi /exec) į .env: JARVIS_CALENDAR_SCRIPT_URL.
 *
 * Be teisingo KEY skriptas nieko nedaro. Jis tik kuria ir trina įvykius jūsų numatytajame kalendoriuje.
 */
const KEY = 'PAKEISKITE-I-SAVO-RAKTA';

function doPost(e) {
  let req;
  try {
    req = JSON.parse(e.postData.contents);
  } catch (err) {
    return out({ ok: false, error: 'bad json' });
  }
  if (KEY.indexOf('PAKEISKITE') === 0 || req.key !== KEY) return out({ ok: false, error: 'bad key' });
  const cal = CalendarApp.getDefaultCalendar();

  if (req.action === 'create') {
    const opts = {};
    if (req.location) opts.location = req.location;
    if (req.description) opts.description = req.description;
    if (req.guests) {
      opts.guests = req.guests;
      opts.sendInvites = true;
    }
    const ev = req.all_day
      ? cal.createAllDayEvent(req.title, new Date(req.start), opts)
      : cal.createEvent(req.title, new Date(req.start), new Date(req.end), opts);
    if (req.reminder_minutes >= 0) {
      ev.removeAllReminders();
      if (req.reminder_minutes > 0) ev.addPopupReminder(req.reminder_minutes);
    }
    return out({ ok: true, id: ev.getId() });
  }

  if (req.action === 'delete') {
    const ev = cal.getEventById(req.id);
    if (!ev) return out({ ok: false, error: 'not found' });
    ev.deleteEvent();
    return out({ ok: true });
  }

  return out({ ok: false, error: 'unknown action' });
}

function out(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
