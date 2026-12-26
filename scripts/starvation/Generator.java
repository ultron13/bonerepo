import java.io.BufferedWriter;
import java.io.FileWriter;
import java.io.InputStream;
import java.io.PrintWriter;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** A thread for each user, as JMeter has, and some work for each result. */
public class Generator {
  public static void main(String[] args) throws Exception {
    int users = Integer.parseInt(args[0]);
    long end = System.currentTimeMillis() + Integer.parseInt(args[1]) * 1000L;
    PrintWriter results = new PrintWriter(new BufferedWriter(new FileWriter(args[2])));
    results.println("timeStamp,elapsed");
    List<Thread> threads = new ArrayList<>();
    for (int i = 0; i < users; i++) {
      final int user = i;
      Thread thread = new Thread(() -> {
        try {
          Thread.sleep(3000L * user / users);
          while (System.currentTimeMillis() < end) {
            long at = System.currentTimeMillis(), from = System.nanoTime();
            HttpURLConnection connection =
                (HttpURLConnection) new URL("http://127.0.0.1:18080/?u=" + user).openConnection();
            try (InputStream body = connection.getInputStream()) {
              body.readAllBytes();
            }
            long took = (System.nanoTime() - from) / 1000000;
            Map<String, String> fields = new HashMap<>();
            for (int j = 0; j < 200; j++) fields.put("f" + j, String.format("%d-%s", at + j, "x"));
            synchronized (results) {
              results.println(at + "," + took + (fields.isEmpty() ? "?" : ""));
            }
          }
        } catch (Exception e) {
          System.err.println(e);
        }
      });
      threads.add(thread);
      thread.start();
    }
    for (Thread thread : threads) thread.join();
    results.close();
  }
}
