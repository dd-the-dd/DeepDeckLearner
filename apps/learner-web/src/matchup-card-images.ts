import { createContext } from 'react';

/** Card name -> the Learner's cached Scryfall image path (/api/scryfall-images/...), given by the server. */
export const CardImages = createContext<Record<string, string>>({});
