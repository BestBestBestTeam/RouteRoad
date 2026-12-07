package com.routeroad;

import com.routeroad.simulation.application.interfaces.ScenarioMutationGuard;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.concurrent.*;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
class ScenarioMutationGuardPostgresTests {
    @Autowired ScenarioMutationGuard guard;
    @Autowired PlatformTransactionManager transactions;

    @Test
    void guardRequiresWriteTransactionAndDoesNotSurviveCompletion() {
        assertThatThrownBy(guard::requireHeld).isInstanceOf(IllegalStateException.class);
        var tx = new TransactionTemplate(transactions);
        tx.executeWithoutResult(
                s -> {
                    guard.lock();
                    guard.requireHeld();
                    guard.lock();
                });
        assertThatThrownBy(guard::requireHeld).isInstanceOf(IllegalStateException.class);
        tx.setReadOnly(true);
        assertThatThrownBy(() -> tx.executeWithoutResult(s -> guard.lock()))
                .isInstanceOf(IllegalStateException.class);
    }

    @Test
    void secondTransactionCannotEnterUntilFirstCompletes() throws Exception {
        var entered = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        var attempted = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first =
                    executor.submit(
                            () ->
                                    new TransactionTemplate(transactions)
                                            .execute(
                                                    s -> {
                                                        guard.lock();
                                                        entered.countDown();
                                                        await(release);
                                                        return true;
                                                    }));
            try {
                assertThat(entered.await(5, TimeUnit.SECONDS)).isTrue();
                var second =
                        executor.submit(
                                () ->
                                        new TransactionTemplate(transactions)
                                                .execute(
                                                        s -> {
                                                            attempted.countDown();
                                                            guard.lock();
                                                            return true;
                                                        }));
                assertThat(attempted.await(5, TimeUnit.SECONDS)).isTrue();
                assertThatThrownBy(() -> second.get(100, TimeUnit.MILLISECONDS))
                        .isInstanceOf(TimeoutException.class);
                release.countDown();
                assertThat(first.get(5, TimeUnit.SECONDS)).isTrue();
                assertThat(second.get(5, TimeUnit.SECONDS)).isTrue();
            } finally {
                release.countDown();
            }
        }
    }

    private static void await(CountDownLatch latch) {
        try {
            if (!latch.await(5, TimeUnit.SECONDS)) {
                throw new IllegalStateException("Latch timeout");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }
}
