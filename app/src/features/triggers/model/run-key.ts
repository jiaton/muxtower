/** What tells one run: its trigger's name and its number, never given twice to one name. */
export const runKey = (name: string, number: number) => `${name} ${number}`
