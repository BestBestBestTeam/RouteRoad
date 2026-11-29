export interface SessionUser {
  id: string;
  name: string;
  role: 'dispatcher' | 'representative';
  representativeId: string | null;
  initials: string;
}

export interface LoginCredentials {
  login: string;
  password: string;
}
