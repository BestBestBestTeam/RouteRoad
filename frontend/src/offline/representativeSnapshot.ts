import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import { z } from 'zod';
import { uuid } from '@/api/dto/common';
import { scheduleSchema, type ScheduleDto } from '@/api/dto/scheduleDto';
import type { SessionUser } from '@/types/session';

const snapshotSchema = z
  .object({
    user: z.object({
      id: uuid,
      role: z.literal('representative'),
      representativeId: uuid,
      name: z.string(),
      initials: z.string(),
    }),
    schedule: scheduleSchema,
    savedAt: z.number(),
  })
  .refine(({ user, schedule }) => {
    const id = user.representativeId;

    return (
      schedule.courier.id === id &&
      (!schedule.route || schedule.route.courier_id === id) &&
      schedule.orders.every((order) => order.assignment?.courier_id === id)
    );
  });

type Snapshot = z.infer<typeof snapshotSchema>;

interface SnapshotDatabase extends DBSchema {
  representative: {
    key: 'current';
    value: { epoch: string; snapshot?: Snapshot };
  };
}

interface WriteToken {
  epoch: string | undefined;
  revision: number;
}

const listeners = new Set<() => void>();
let database: Promise<IDBPDatabase<SnapshotDatabase>> | undefined;
let channel: BroadcastChannel | undefined;
let revision = 0;
let readable = true;

function openSnapshots() {
  database ??= openDB<SnapshotDatabase>('routeroad-offline', 1, {
    upgrade(db) {
      db.createObjectStore('representative');
    },
  }).catch((error: unknown) => {
    database = undefined;
    throw error;
  });

  return database;
}

function notifyInvalidated() {
  revision++;

  for (const listener of listeners) {
    listener();
  }
}

function snapshotChannel() {
  if (!channel && typeof window !== 'undefined' && typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel('routeroad-offline');
    channel.addEventListener('message', () => {
      readable = false;
      notifyInvalidated();
    });
  }

  return channel;
}

export function subscribeToSnapshotInvalidation(listener: () => void) {
  listeners.add(listener);
  snapshotChannel();

  return () => listeners.delete(listener);
}

export function snapshotRevision() {
  return revision;
}

export async function readRepresentativeSnapshot(): Promise<Snapshot | null> {
  if (!readable) {
    return null;
  }

  const started = revision;

  try {
    const db = await openSnapshots();
    const state = await db.get('representative', 'current');
    const parsed = snapshotSchema.safeParse(state?.snapshot);

    return started === revision && parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}

/** После выхода или смены сценария запрос со старым маркером не сможет записать снимок. */
export async function beginSnapshotWrite(): Promise<WriteToken | null> {
  const started = revision;

  try {
    const db = await openSnapshots();
    const state = await db.get('representative', 'current');

    return started === revision ? { epoch: state?.epoch, revision } : null;
  } catch {
    return null;
  }
}

export async function saveRepresentativeSnapshot(
  token: WriteToken | null,
  user: SessionUser,
  schedule: ScheduleDto,
  signal: AbortSignal,
) {
  if (!token || signal.aborted || token.revision !== revision) {
    return;
  }

  const snapshot = snapshotSchema.safeParse({ user, schedule, savedAt: Date.now() });

  if (!snapshot.success) {
    return;
  }

  try {
    const db = await openSnapshots();
    const tx = db.transaction('representative', 'readwrite');
    const previous = await tx.store.get('current');

    if (signal.aborted || token.revision !== revision || previous?.epoch !== token.epoch) {
      await tx.done;

      return;
    }

    const priorSnapshot = previous?.snapshot;
    const changedOwner =
      priorSnapshot &&
      (priorSnapshot.user.id !== user.id ||
        priorSnapshot.schedule.clock.scenario_id !== schedule.clock.scenario_id);

    await tx.store.put(
      {
        epoch: changedOwner ? crypto.randomUUID() : (previous?.epoch ?? crypto.randomUUID()),
        snapshot: snapshot.data,
      },
      'current',
    );
    await tx.done;

    if (token.revision === revision) {
      readable = true;
      notifyInvalidated();
    }

    if (changedOwner) {
      snapshotChannel()?.postMessage('cleared');
    }
  } catch {
    // Недоступное хранилище не мешает показывать подтверждённое расписание онлайн.
  }
}

export async function clearRepresentativeSnapshot() {
  readable = false;
  notifyInvalidated();

  try {
    const db = await openSnapshots();

    await db.put('representative', { epoch: crypto.randomUUID() }, 'current');
  } catch {
    // В этой вкладке снимок уже скрыт. Онлайн-сессия продолжает работать.
  } finally {
    snapshotChannel()?.postMessage('cleared');
  }
}

export async function discardSnapshotForOtherUser(user: SessionUser) {
  try {
    const db = await openSnapshots();
    const tx = db.transaction('representative', 'readwrite');
    const state = await tx.store.get('current');

    const storedUser = state?.snapshot?.user;

    if (
      storedUser &&
      (storedUser.id !== user.id ||
        user.role !== 'representative' ||
        storedUser.representativeId !== user.representativeId)
    ) {
      await tx.store.put({ epoch: crypto.randomUUID() }, 'current');
      await tx.done;
      readable = false;
      notifyInvalidated();
      snapshotChannel()?.postMessage('cleared');

      return;
    }

    await tx.done;
  } catch {
    // Показ онлайн-данных не зависит от IndexedDB.
  }
}
