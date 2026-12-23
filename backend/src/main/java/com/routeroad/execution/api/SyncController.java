package com.routeroad.execution.api;

import com.routeroad.auth.infrastructure.security.AccountPrincipal;
import com.routeroad.execution.api.dto.*;
import com.routeroad.execution.application.service.SyncService;
import jakarta.validation.Valid;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

@RestController
@Profile("!context-smoke")
public class SyncController {
    private final SyncService service;

    public SyncController(SyncService service) {
        this.service = service;
    }

    @PostMapping("/api/sync")
    public SyncResult synchronize(
            @Valid @RequestBody SyncRequest body,
            @RequestHeader("X-Scenario-ID") UUID scenario,
            @AuthenticationPrincipal AccountPrincipal user) {
        return service.synchronize(user.accountId(), scenario, body);
    }
}
