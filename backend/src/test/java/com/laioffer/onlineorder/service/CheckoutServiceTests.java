package com.laioffer.onlineorder.service;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.server.ResponseStatusException;

class CheckoutServiceTests {
    private JdbcTemplate jdbc;
    private AnalyticsEventService events;
    private CheckoutService service;

    @BeforeEach void setUp() {
        jdbc = mock(JdbcTemplate.class);
        events = mock(AnalyticsEventService.class);
        service = new CheckoutService(jdbc, events);
        when(jdbc.queryForObject(anyString(), eq(Long.class), eq(1L))).thenReturn(2L);
    }

    Map<String,Object> line(int quantity, String price) {
        return Map.of("menu_item_id",3L,"menu_item_name","Noodles","restaurant_id",4L,
                "quantity",quantity,"price",new BigDecimal(price));
    }

    @Test void snapshotsExactCentsAndLinesBeforeClearingCart() {
        when(jdbc.queryForList(anyString(), eq(2L))).thenReturn(List.of(line(2,"10.59"),line(3,"3.09")));
        UUID orderId = service.checkout(1L, "session-1");
        var insert = mockingDetails(jdbc).getInvocations().stream()
                .filter(i -> i.getMethod().getName().equals("update") &&
                        i.getArgument(0, String.class).contains("INSERT INTO checkout_orders")).findFirst().orElseThrow();
        assertEquals(orderId, insert.getArgument(1));
        assertEquals(AnalyticsEventService.sessionKey("session-1"), insert.getArgument(3));
        assertEquals(3045L, ((Number) insert.getArgument(5)).longValue());
        var order = inOrder(jdbc, events);
        order.verify(jdbc).update(contains("INSERT INTO checkout_orders"), any(),any(),any(),any(),any(),any());
        order.verify(jdbc, times(2)).update(contains("INSERT INTO checkout_order_lines"),
                any(),any(),any(),any(),any(),any(),any(),any());
        order.verify(events).record(1L,"session-1","checkout_completed",orderId);
        order.verify(jdbc).update("DELETE FROM order_items WHERE cart_id=?",2L);
        order.verify(jdbc).update("UPDATE carts SET total_price=0 WHERE id=?",2L);
    }

    @Test void emptyCartReturnsConflictWithoutCreatingAnOrder() {
        when(jdbc.queryForList(anyString(), eq(2L))).thenReturn(List.of());
        ResponseStatusException exception = assertThrows(ResponseStatusException.class,
                () -> service.checkout(1L,"session-1"));
        assertEquals(409,exception.getStatusCode().value());
        assertTrue(mockingDetails(jdbc).getInvocations().stream().noneMatch(i->i.getMethod().getName().equals("update")));
        verifyNoInteractions(events);
    }

    @Test void invalidMoneyOrQuantityIsRejectedBeforePersistence() {
        for (var row : List.of(line(1,"1.001"),line(1,"-1.00"),line(0,"1.00"))) {
            when(jdbc.queryForList(anyString(),eq(2L))).thenReturn(List.of(row));
            assertThrows(RuntimeException.class,()->service.checkout(1L,"session-1"));
        }
        assertTrue(mockingDetails(jdbc).getInvocations().stream().noneMatch(i->i.getMethod().getName().equals("update")));
    }

    @Test void completionEventFailurePreventsCartDeletion() {
        when(jdbc.queryForList(anyString(),eq(2L))).thenReturn(List.of(line(1,"10.00")));
        doThrow(new DataAccessResourceFailureException("test outage")).when(events)
                .record(eq(1L),eq("session-1"),eq("checkout_completed"),any(UUID.class));
        assertThrows(DataAccessResourceFailureException.class,()->service.checkout(1L,"session-1"));
        verify(jdbc,never()).update(startsWith("DELETE"),anyLong());
    }
}
