// The longest text the server accepts; keep these in step with
// MAX_DESCRIPTION_LENGTH and MAX_TEXT_LENGTH in oh_queue/views.py.

// A ticket's description, and the description template, welcome message and
// ticket prompt staff write.
export const MAX_DESCRIPTION_LENGTH = 5000;
// Questions, a group's description, chat messages and names, and the party's
// name and the magic word.
export const MAX_TEXT_LENGTH = 255;
// The longest juggling delay, in minutes; MAX_JUGGLING_DELAY in oh_queue/views.py.
export const MAX_JUGGLING_DELAY = 24 * 60;
