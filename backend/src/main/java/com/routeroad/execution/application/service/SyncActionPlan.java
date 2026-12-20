package com.routeroad.execution.application.service;

import com.routeroad.execution.api.dto.SyncAction;
import com.routeroad.shared.application.exception.CommandException;
import java.util.*;

/** Упорядочивает только доставку. Проверки статусов и версий остаются в MeetingService. */
public record SyncActionPlan(List<SyncAction> ordered, Set<UUID> cycles) {
    public static SyncActionPlan of(List<SyncAction> input) {
        var actions = new LinkedHashMap<UUID, SyncAction>();
        for (var action : input) {
            var old = actions.putIfAbsent(action.clientActionId(), action);
            if (old != null && !old.equals(action)) {
                throw new CommandException(
                        409, "IDEMPOTENCY_KEY_REUSED", "Один ID содержит разные действия");
            }
        }
        var cycles = new HashSet<UUID>();
        var visited = new HashSet<UUID>();
        for (var start : actions.keySet()) {
            var path = new LinkedHashSet<UUID>();
            UUID next = start;
            while (next != null
                    && actions.containsKey(next)
                    && !visited.contains(next)
                    && path.add(next)) {
                next = actions.get(next).previousActionId();
            }
            if (next != null && path.contains(next)) {
                boolean inCycle = false;
                for (var id : path) {
                    inCycle |= id.equals(next);
                    if (inCycle) {
                        cycles.add(id);
                    }
                }
            }
            visited.addAll(path);
        }
        var children = new LinkedHashMap<UUID, List<UUID>>();
        actions.values()
                .forEach(
                        a -> {
                            if (a.previousActionId() != null) {
                                children.computeIfAbsent(
                                                a.previousActionId(), k -> new ArrayList<>())
                                        .add(a.clientActionId());
                            }
                        });
        // Среди доступных шагов первым идёт самый ранний в пакете, включая только что
        // разблокированные.
        var position = new HashMap<UUID, Integer>();
        actions.keySet().forEach(id -> position.put(id, position.size()));
        var ready = new PriorityQueue<UUID>(Comparator.comparingInt(position::get));
        actions.values()
                .forEach(
                        a -> {
                            if (a.previousActionId() == null
                                    || !actions.containsKey(a.previousActionId())
                                    || cycles.contains(a.clientActionId())) {
                                ready.add(a.clientActionId());
                            }
                        });
        var done = new HashSet<UUID>();
        var ordered = new ArrayList<SyncAction>();
        while (!ready.isEmpty()) {
            var id = ready.remove();
            if (!done.add(id)) {
                continue;
            }
            ordered.add(actions.get(id));
            ready.addAll(children.getOrDefault(id, List.of()));
        }
        return new SyncActionPlan(List.copyOf(ordered), Set.copyOf(cycles));
    }
}
