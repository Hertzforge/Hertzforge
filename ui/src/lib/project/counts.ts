/** What an object holds, "4 records, 750000 samples", with the thousands of each count set apart. A number with no word for what it counts is no count. */
export const counted = (holds: string): string => holds.replace(/(?<![\d.,])\d{4,}(?= [a-z])/g, (digits) => Number(digits).toLocaleString('en-US'));
