package com.routeroad.shared.api.dto;

import java.time.Instant;

public record Resolution(Instant at, Actor actor, String reason) {}
