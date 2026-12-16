export function formatVisitNumber(value: string): string {
  const sequence = /^(?:RR-\d{8}-)?(\d+)$/i.exec(value)?.[1];

  return sequence?.replace(/^0+(?=\d)/, '') ?? value;
}

/** Подписи из истории и алертов могут уже содержать ссылку на заявку внутри текста. */
export function formatVisitReferences(text: string): string {
  return text.replace(/(?:[#№]\s*)?\bRR-\d{8}-\d+\b|[#№]\s*0\d+\b/gi, (reference) =>
    formatVisitNumber(reference.replace(/^[#№]\s*/, '')),
  );
}
