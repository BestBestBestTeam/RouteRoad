package com.routeroad.planning.infrastructure.client;

import com.routeroad.planning.application.interfaces.*;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.shared.application.exception.RetryableCommandException;
import java.net.URI;
import java.net.http.HttpClient;
import java.time.Duration;
import java.util.Set;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.http.converter.json.JacksonJsonHttpMessageConverter;
import org.springframework.web.client.*;
import tools.jackson.databind.DeserializationFeature;
import tools.jackson.databind.json.JsonMapper;

/** Только HTTP. Retry и атомарное применение принадлежат существующему worker и InitialPlanningOperation. */
public final class HttpInitialPlanningClient
        implements InitialPlanningClient, ReassignmentClient, AutoCloseable {
    private final HttpClient transport;
    private final RestClient client;

    public HttpInitialPlanningClient(
            URI baseUrl, Duration connectTimeout, Duration readTimeout, JsonMapper json) {
        if (baseUrl.getScheme() == null
                || !Set.of("http", "https").contains(baseUrl.getScheme())
                || baseUrl.getHost() == null
                || baseUrl.getUserInfo() != null
                || baseUrl.getQuery() != null
                || baseUrl.getFragment() != null
                || connectTimeout.isZero()
                || connectTimeout.isNegative()
                || readTimeout.isZero()
                || readTimeout.isNegative()) {
            throw new IllegalArgumentException("Invalid planning HTTP settings");
        }
        transport =
                HttpClient.newBuilder()
                        .connectTimeout(connectTimeout)
                        .followRedirects(HttpClient.Redirect.NEVER)
                        .build();
        var requests = new JdkClientHttpRequestFactory(transport);
        requests.setReadTimeout(readTimeout);
        // Допускаем null в необязательных полях. Для пропущенных полей и null вместо числа нужна
        // ошибка.
        var wireJson =
                json.rebuild()
                        .enable(
                                DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES,
                                DeserializationFeature.FAIL_ON_MISSING_CREATOR_PROPERTIES,
                                DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES)
                        .build();
        client =
                RestClient.builder()
                        .baseUrl(baseUrl.toString())
                        .requestFactory(requests)
                        .configureMessageConverters(
                                converters ->
                                        converters.addCustomConverter(
                                                new JacksonJsonHttpMessageConverter(wireJson)))
                        .build();
    }

    @Override
    public AssignResponse assign(
            AssignRequest request, java.util.UUID scenarioId, java.util.UUID executionToken) {
        return post("/assign", request, scenarioId, executionToken, AssignResponse.class);
    }

    @Override
    public Response reassign(
            Request request, java.util.UUID scenarioId, java.util.UUID executionToken) {
        return post("/reassign", request, scenarioId, executionToken, Response.class);
    }

    private <T> T post(
            String path,
            Object request,
            java.util.UUID scenarioId,
            java.util.UUID executionToken,
            Class<T> responseType) {
        try {
            return client.post()
                    .uri(path)
                    .header("X-Scenario-ID", scenarioId.toString())
                    .header("X-Execution-Token", executionToken.toString())
                    .contentType(MediaType.APPLICATION_JSON)
                    .accept(MediaType.APPLICATION_JSON)
                    .body(request)
                    .exchange(
                            (outgoing, response) -> {
                                int status = response.getStatusCode().value();
                                if (status == 429 || status >= 500) {
                                    throw new RetryableCommandException();
                                }
                                if (status == 409) {
                                    throw new CommandException(
                                            409,
                                            "VERSION_CONFLICT",
                                            "Исходные данные изменились во время расчёта");
                                }
                                if (status == 400) {
                                    throw new CommandException(
                                            400,
                                            "VALIDATION_ERROR",
                                            "Расчётчик отклонил параметры планирования");
                                }
                                if (!response.getStatusCode().is2xxSuccessful()) {
                                    throw new CommandException(
                                            503,
                                            "PLANNER_UNAVAILABLE",
                                            "Расчётчик маршрутов недоступен");
                                }
                                var result = response.bodyTo(responseType);
                                if (result == null) {
                                    throw invalidResponse();
                                }
                                return result;
                            });
        } catch (ResourceAccessException unavailable) {
            // Сохраняемый retry повторит те же request_id, now и config. Текст сетевого исключения
            // наружу не передаётся.
            throw new RetryableCommandException();
        } catch (RestClientException invalid) {
            // Таймаут чтения тела тоже требует сетевого повтора, даже если заголовки уже получены.
            for (Throwable cause = invalid; cause != null; cause = cause.getCause()) {
                if (cause instanceof java.io.IOException) {
                    throw new RetryableCommandException();
                }
            }
            throw invalidResponse();
        }
    }

    private static CommandException invalidResponse() {
        return new CommandException(500, "INVALID_PLAN", "Расчётчик вернул некорректный план");
    }

    @Override
    public void close() {
        transport.close();
    }
}
