export function formatServiceDate(serviceDate: string): string {
  const date = new Date(`${serviceDate}T12:00:00+07:00`);

  if (Number.isNaN(date.getTime())) {
    return 'Рабочий день';
  }

  const label = new Intl.DateTimeFormat('ru-RU', {
    weekday: 'short',
    day: 'numeric',
    month: 'long',
    timeZone: 'Asia/Novosibirsk',
  }).format(date);

  return label.charAt(0).toUpperCase() + label.slice(1);
}

/** Модельное время показывается в часовом поясе рабочего города, не устройства. */
export function formatModelTime(value: string) {
  return new Intl.DateTimeFormat('ru-RU', {
    timeZone: 'Asia/Novosibirsk',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(value));
}
