package com.routeroad.execution.api.dto;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import java.util.List;

public record SyncRequest(@NotNull List<@NotNull @Valid SyncAction> actions) {}
