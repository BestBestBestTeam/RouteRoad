package com.routeroad.workday.api.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.offices.api.OfficeView;
import com.routeroad.shared.api.dto.Clock;
import java.time.LocalDate;
import java.util.List;

public record WorkdayView(LocalDate date, WorkdayCounts counts,
                          @JsonProperty("has_routes") boolean hasRoutes, String algorithm,
                          List<OfficeView> offices, Clock clock) {}
