package com.routeroad.simulation.application.service;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.simulation.application.interfaces.GeneratedScenario;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

/** Подготавливает учётки для ручных прогонов и симулятора в учебном режиме. */
@Component
@Profile("!context-smoke")
public class DemoRepresentativeAccounts {
    private final AccountService accounts;
    private final String password;

    public DemoRepresentativeAccounts(
            AccountService accounts,
            @Value("${routeroad.demo.representative-password:}") String password) {
        if (password.length() > 1024) {
            throw new IllegalArgumentException(
                    "Demo representative password exceeds 1024 characters");
        }
        this.accounts = accounts;
        this.password = password;
    }

    public void create(UUID scenarioId, List<GeneratedScenario.Courier> couriers) {
        if (password.isBlank()) {
            return;
        }

        int number = 0;
        for (var courier :
                couriers.stream()
                        .sorted(Comparator.comparing(GeneratedScenario.Courier::id))
                        .toList()) {
            String login = String.format(Locale.ROOT, "rep-%02d", ++number);
            accounts.register(scenarioId, login, password, courier.name(), courier.id());
        }
    }
}
