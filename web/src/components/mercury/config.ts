/** Stage advances only after this attempt's preceding engineering checks pass. */
export type MercuryStage = "points" | "phase" | "silver";
export const MERCURY_STAGE: MercuryStage = "silver";
// The dossier presentation replaces the liquid layer; fold and transit logic stay intact.
export const MERCURY_ENABLED = false;
