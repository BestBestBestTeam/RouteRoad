/** Первые буквы двух частей имени нужны только для оформления аватара. */
export function formatInitials(name: string) {
  return name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0])
    .join('')
    .toUpperCase();
}
