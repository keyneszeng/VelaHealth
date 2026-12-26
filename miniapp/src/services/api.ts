import Taro from '@tarojs/taro';

declare const process: { env: Record<string, string | undefined> };

// 构建时注入：TARO_APP_API_BASE_URL=https://api.your-domain.com npm run build:weapp
const BASE_URL = (process.env.TARO_APP_API_BASE_URL || 'https://api.example.invalid').replace(/\/$/, '');

export async function request<T>(
  path: string,
  method: 'GET' | 'POST' = 'GET',
  data?: Record<string, unknown>
): Promise<T> {
  const token = Taro.getStorageSync('auth_token') as string;
  const res = await Taro.request({
    url: `${BASE_URL}${path}`,
    method,
    data,
    header: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });
  if (res.statusCode === 401 && token) {
    Taro.removeStorageSync('auth_token');
    void Taro.navigateTo({ url: '/pages/login/index' });
  }
  if (res.statusCode >= 400) {
    const errMsg = (res.data as { detail?: string })?.detail || '请求失败';
    throw new Error(`${res.statusCode}: ${errMsg}`);
  }
  return res.data as T;
}
