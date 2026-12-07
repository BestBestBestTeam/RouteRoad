package com.routeroad.shared.infrastructure.worker;

import com.routeroad.shared.application.service.BusinessCommandService;
import jakarta.annotation.PreDestroy;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Два ограниченных контура: зависший генератор не занимает исполнитель reset. Источник очереди — PostgreSQL. */
@Component
@Profile("!context-smoke")
@ConditionalOnProperty(
        name = "routeroad.commands.worker.enabled",
        havingValue = "true",
        matchIfMissing = true)
public class CommandWorker {
    private final BusinessCommandService commands;
    private final ExecutorService executor =
            new ThreadPoolExecutor(2, 2, 0L, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(2));
    private final Semaphore computation = new Semaphore(1);
    private final Semaphore control = new Semaphore(1);
    private final ConcurrentMap<UUID, BusinessCommandService.Lease> running =
            new ConcurrentHashMap<>();

    public CommandWorker(BusinessCommandService commands) {
        this.commands = commands;
    }

    @Scheduled(fixedDelayString = "${routeroad.commands.poll-delay-ms:500}")
    public void tick() {
        try {
            for (var lease : running.values()) {
                if (!commands.heartbeat(lease)) {
                    running.remove(lease.command().id());
                }
            }
            if (commands.types().contains("SCENARIO_RESET")) {
                dispatch(Set.of("SCENARIO_RESET"), control);
            }
            var types = new HashSet<>(commands.types());
            types.remove("SCENARIO_RESET");
            dispatch(types, computation);
        } catch (RuntimeException temporary) {
            // Сохранённые команды переживают недоступность БД; SQL и параметры подключения в журнал
            // не выводятся.
            org.slf4j.LoggerFactory.getLogger(getClass())
                    .warn("Command polling temporarily unavailable");
        }
    }

    private void dispatch(Set<String> types, Semaphore capacity) {
        if (types.isEmpty() || !capacity.tryAcquire()) {
            return;
        }
        BusinessCommandService.Lease lease;
        try {
            var next = commands.claim(types);
            if (next.isEmpty()) {
                capacity.release();
                return;
            }
            lease = next.get();
        } catch (RuntimeException failure) {
            capacity.release();
            throw failure;
        }
        running.put(lease.command().id(), lease);
        try {
            executor.execute(
                    () -> {
                        try {
                            commands.execute(lease);
                        } finally {
                            running.remove(lease.command().id());
                            capacity.release();
                        }
                    });
        } catch (RejectedExecutionException stopping) {
            running.remove(lease.command().id());
            capacity.release();
        }
        // После остановки воркера команда RUNNING станет доступна, когда истечёт срок владения.
    }

    @PreDestroy
    public void stop() {
        executor.shutdownNow();
        try {
            executor.awaitTermination(5, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }
}
