import { useQuery } from '@tanstack/react-query';
import { newsAPI, type NewsResponse } from '../api/client';
import type { SportId } from '../config/sports';

const NEWS_FETCHERS: Record<SportId, () => Promise<NewsResponse>> = {
  nfl: () => newsAPI.getAll(),
  nba: () => newsAPI.getAllNba(),
  mlb: () => newsAPI.getAllMlb(),
};

const NEWS_REFETCH_MS = 5 * 60_000;

export const useNews = () => {
  return useQuery({
    queryKey: ['news'],
    queryFn: () => newsAPI.getAll(),
    refetchInterval: NEWS_REFETCH_MS,
  });
};

export const useNbaNews = () => {
  return useQuery({
    queryKey: ['nba', 'news'],
    queryFn: () => newsAPI.getAllNba(),
    refetchInterval: NEWS_REFETCH_MS,
  });
};

export const useNewsFor = (sport: SportId) => {
  return useQuery({
    queryKey: [sport, 'news'],
    queryFn: () => NEWS_FETCHERS[sport](),
    refetchInterval: NEWS_REFETCH_MS,
  });
};
