/** Моки включаются явно и только в dev; сбой Java не переключает источник данных. */
export const apiConfig = {
  baseUrl: '/api',
  mocking: import.meta.env.DEV && import.meta.env.MODE === 'mock',
};
