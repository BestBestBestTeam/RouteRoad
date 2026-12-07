package com.routeroad.shared.api.controller;

import com.routeroad.shared.api.dto.OperationView;
import com.routeroad.shared.application.service.OperationQueryService;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;

@RestController
@Profile("!context-smoke")
public class OperationController {
    private final OperationQueryService operations;

    public OperationController(OperationQueryService operations) {
        this.operations = operations;
    }

    @GetMapping("/api/operations/{id}")
    public OperationView get(@PathVariable UUID id, Authentication authentication) {
        return operations.get(id, authentication.getName());
    }
}
