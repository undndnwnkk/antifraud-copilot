import { readSettings } from "./settings";

export const config = readSettings(import.meta.env);
