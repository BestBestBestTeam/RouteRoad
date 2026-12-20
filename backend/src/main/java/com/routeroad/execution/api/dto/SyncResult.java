package com.routeroad.execution.api.dto;

import com.routeroad.shared.api.dto.Clock;
import java.util.List;

public record SyncResult(List<SyncItemResult> results, Clock clock) {}
