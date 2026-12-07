import { createContext, useContext, useState, useEffect, ReactNode } from 'react';
import { User } from '../types';
import apiService from '../services/api';
import { demoEmail, demoPassword, demoToken, useBackendAuth } from '../utils/authConfig';
import { UNAUTHORIZED_EVENT } from '../services/http';

interface AuthContextType {
  user: User | null;
  login: (email: string, password: string) => Promise<boolean>;
  logout: () => void;
  register: (email: string, password: string, name: string, role: User['role']) => Promise<boolean>;
  isLoading: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}

interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    // Check for saved login on mount
    const savedUser = localStorage.getItem('user');
    const savedToken = localStorage.getItem('kmrl_token');
    
    if (savedUser && savedToken && useBackendAuth === (savedToken !== demoToken)) {
      try {
        const parsedUser = JSON.parse(savedUser);
        setUser(parsedUser);
        console.log('✅ Auto-login successful from localStorage');
      } catch (error) {
        console.error('Failed to parse saved user:', error);
        localStorage.removeItem('user');
        apiService.clearToken();
      }
    } else if (savedToken) {
      localStorage.removeItem('user');
      apiService.clearToken();
    }
    
    setIsLoading(false);
    // Server-side sign-in: confirm the stored token is still valid. A 401 from any backend call (expired or revoked
    // token) signs the user out; a network error (for example a backend that is still starting) does not.
    if (useBackendAuth && savedToken && savedToken !== demoToken) void apiService.getCurrentUser();
    const signOut = () => {
      if (!useBackendAuth) return;
      apiService.clearToken();
      localStorage.removeItem('user');
      setUser(null);
    };
    window.addEventListener(UNAUTHORIZED_EVENT, signOut);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, signOut);
  }, []);

  const login = async (email: string, password: string): Promise<boolean> => {
    setIsLoading(true);
    
    try {
      if (!useBackendAuth) {
        if (email.trim().toLowerCase() !== demoEmail.trim().toLowerCase() || password !== demoPassword) {
          return false;
        }

        const demoUser: User = {
          _id: 'admin-user-123',
          firstName: 'Demo',
          lastName: 'Admin',
          fullName: 'Demo Admin',
          email: demoEmail,
          role: 'admin',
          employeeId: 'DEMO001',
          department: 'Administration',
          designation: 'System Administrator',
          phoneNumber: '+91-9999999999',
          shiftPattern: 'day',
          permissions: ['read', 'write', 'admin', 'data_ingestion', 'user_management'],
          isActive: true,
          managedDepartments: ['Administration', 'Operations', 'Management', 'Technical'],
          integrationAccess: {
            email: true,
            whatsapp: true,
            iotFeeds: true,
            regulatoryPortals: true
          },
          emergencyContact: {
            name: 'Emergency Contact',
            relationship: 'Organization',
            phone: '+91-8888888888'
          },
          lastLogin: new Date().toISOString(),
          createdAt: new Date().toISOString(),
          updatedAt: new Date().toISOString()
        };
        
        setUser(demoUser);
        localStorage.setItem('user', JSON.stringify(demoUser));
        apiService.setToken(demoToken);
        return true;
      }

      const response = await apiService.login(email.trim(), password);
      if (!response.success) {
        return false;
      }

      setUser(response.data.user);
      localStorage.setItem('user', JSON.stringify(response.data.user));
      return true;
    } catch {
      return false;
    } finally {
      setIsLoading(false);
    }
  };

  const register = async (email: string, _password: string, name: string, role: User['role']): Promise<boolean> => {
    setIsLoading(true);
    
    try {
      // Mock successful registration since register endpoint might not be public
      const mockUser: User = {
        _id: Date.now().toString(),
        firstName: name.split(' ')[0] || name,
        lastName: name.split(' ').slice(1).join(' ') || '',
        fullName: name,
        email: email,
        role: role,
        employeeId: `DEMO${String(Date.now()).slice(-4)}`,
        department: role === 'admin' ? 'Administration' : 
                   role === 'manager' ? 'Management' : 
                   role === 'employee' ? 'Operations' : 'General',
        designation: role.charAt(0).toUpperCase() + role.slice(1),
        phoneNumber: '9876543210',
        shiftPattern: 'day',
        permissions: [],
        isActive: true,
        emergencyContact: {
          name: 'Emergency Contact',
          relationship: 'Family',
          phone: '9876543211'
        },
        createdAt: new Date().toISOString(),
        // Legacy compatibility
        id: Date.now().toString(),
        name: name,
        created_at: new Date().toISOString()
      };
      
      setUser(mockUser);
      localStorage.setItem('user', JSON.stringify(mockUser));
      
      setIsLoading(false);
      return true;
    } catch (error) {
      console.error('Registration failed:', error);
      setIsLoading(false);
      return false;
    }
  };

  const logout = () => {
    if (useBackendAuth) {
      void apiService.logout();
    } else {
      apiService.clearToken();
    }

    setUser(null);
    localStorage.removeItem('user');
  };

  const value = {
    user,
    login,
    logout,
    register,
    isLoading,
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}
