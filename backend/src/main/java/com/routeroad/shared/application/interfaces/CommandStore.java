package com.routeroad.shared.application.interfaces;

import com.routeroad.shared.domain.CommandRecord;
import java.time.Instant;
import java.util.*;

public interface CommandStore {
    Optional<CommandRecord> find(UUID id);

    Optional<CommandRecord> find(UUID actor, UUID key);

    Optional<CommandRecord> findPlanningRequest(UUID requestId);

    Optional<CommandRecord> next(Collection<String> types, Instant realNow);

    boolean unfinished(UUID scenario, String type);

    List<CommandRecord> unfinished(UUID scenario);

    CommandRecord save(CommandRecord command);

    void archiveClocks(UUID scenario, com.routeroad.shared.api.dto.Clock clock);
}
