// The query client of the screens. A 401 from any request means the session ended.
import { MutationCache, QueryCache, QueryClient, type Query } from "@tanstack/react-query";
import { ApiError } from "@/api/client";

export const SESSION_KEY = ["session"] as const;

const unauthorized = (error: unknown) => error instanceof ApiError && error.status === 401;

export function createQueryClient(): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError: (error, query) => ended(error, query) }),
    mutationCache: new MutationCache({ onError: (error) => ended(error) }),
    defaultOptions: { queries: { retry: (count, error) => !unauthorized(error) && count < 3 } },
  });
  function ended(error: unknown, query?: Query<unknown, unknown, unknown>) {
    if (unauthorized(error) && query?.queryKey[0] !== SESSION_KEY[0]) void client.invalidateQueries({ queryKey: SESSION_KEY });
  }
  return client;
}
