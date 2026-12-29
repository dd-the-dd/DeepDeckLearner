/** Whether the AI entrants of competitions are named in English, remembered on this computer. */
const KEY = 'deepdeck.competition.englishNames';
export const readEnglishNames = () => { try { return localStorage.getItem(KEY) === '1'; } catch { return false; } };
export const saveEnglishNames = (on: boolean) => { try { localStorage.setItem(KEY, on ? '1' : '0'); } catch { /* the choice lasts for this visit */ } };
