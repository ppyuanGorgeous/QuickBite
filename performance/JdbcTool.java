import java.sql.*;
import java.nio.charset.StandardCharsets;

/** Tiny benchmark helper: executes supplied SQL only against the isolated local cluster. */
class JdbcTool {
    public static void main(String[] args) throws Exception {
        if (args.length != 2 || !args[0].matches("jdbc:postgresql://127\\.0\\.0\\.1:[0-9]+/(postgres|onlineorder)"))
            throw new IllegalArgumentException("Only the benchmark loopback databases are allowed");
        String sql = new String(System.in.readAllBytes(), StandardCharsets.UTF_8);
        try (Connection connection = DriverManager.getConnection(args[0], args[1], "");
             Statement statement = connection.createStatement()) {
            boolean result = statement.execute(sql);
            while (true) {
                if (result) {
                    try (ResultSet rows = statement.getResultSet()) {
                        int columns = rows.getMetaData().getColumnCount();
                        while (rows.next()) {
                            for (int i = 1; i <= columns; i++) {
                                if (i > 1) System.out.print('\t');
                                System.out.print(rows.getString(i));
                            }
                            System.out.println();
                        }
                    }
                } else if (statement.getUpdateCount() == -1) break;
                result = statement.getMoreResults();
            }
        }
    }
}
